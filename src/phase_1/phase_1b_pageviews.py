import argparse, calendar, concurrent.futures as cf, hashlib, json, math, random
import statistics, sys, time, urllib.parse
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratelimit import brief, configure, get_json as get, stats

SCHEMA = "1b.4"
API = "https://en.wikipedia.org/w/api.php"
N_YEARS = 5
FIRST_MONTH, LAST_MONTH = "202111", "202610"


def _month_range(first, last):
    y, m, out = int(first[:4]), int(first[4:]), []
    while f"{y}{m:02d}" <= last:
        out.append(f"{y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return tuple(out)


EXPECTED_MONTHS = _month_range(FIRST_MONTH, LAST_MONTH)
assert len(EXPECTED_MONTHS) == 12 * N_YEARS, len(EXPECTED_MONTHS)
LAST_12 = EXPECTED_MONTHS[-12:]
START = FIRST_MONTH + "01"
END = LAST_MONTH + f"{calendar.monthrange(int(LAST_MONTH[:4]), int(LAST_MONTH[4:]))[1]:02d}"
PV = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/"
      "all-access/user/{title}/monthly/" + START + "/" + END)


def monthly_series(title):
    d, err = get(PV.format(title=urllib.parse.quote(title.replace(" ", "_"), safe="")))
    if err == "404":
        return [], "no_data"
    if err:
        return [], f"error:{err}"
    items = d.get("items", [])
    if not items:
        return [], "no_data"
    by_month = {}
    for i in items:
        mo = i["timestamp"][:6]
        if mo in by_month:
            return [], f"error:duplicate_month:{mo}"
        if mo not in EXPECTED_MONTHS:
            return [], f"error:month_outside_window:{mo}"
        by_month[mo] = i["views"]
    series = [{"month": mo, "views": by_month[mo]} for mo in sorted(by_month)]
    return series, ("ok" if len(by_month) == len(EXPECTED_MONTHS) else "partial_window")


def first_revision(pageid):
    params = {"action": "query", "format": "json", "prop": "revisions",
              "rvdir": "newer", "rvlimit": "1", "rvprop": "timestamp",
              "pageids": str(pageid)}
    d, err = get(API + "?" + urllib.parse.urlencode(params))
    if err:
        return None, err
    pg = d.get("query", {}).get("pages", {}).get(str(pageid), {})
    if "missing" in pg:
        return None, "page_missing"
    revs = pg.get("revisions") or []
    if not revs:
        return None, "no_revisions"
    return revs[0]["timestamp"], None


def classify(raw_status, missing, created):
    created_month = created[:4] + created[5:7]
    if created_month > LAST_MONTH:
        return "created_after_window"
    if raw_status == "no_data":
        return "no_data"
    if created_month > FIRST_MONTH and all(m <= created_month for m in missing):
        return "recent"
    return "gap"


def popularity_fields(series, status):
    views = [m["views"] for m in series]
    by_month = {m["month"]: m["views"] for m in series}
    observed = sum(views) if series else None
    complete = status == "ok"
    total = observed if complete else None
    mean_annual = total / N_YEARS if complete else None
    return {
        "total_pageviews_5y": total,
        "mean_annual_pageviews": mean_annual,
        "log10_mean_annual": math.log10(1 + mean_annual) if complete else None,
        "median_monthly_pageviews": statistics.median(views) if complete else None,
        "annual_pageviews_1y": (sum(by_month[m] for m in LAST_12)
                                if all(m in by_month for m in LAST_12) else None),
        "observed_pageviews": observed,
        "annualized_observed": observed / len(series) * 12 if series else None,
    }


def atomic_write_text(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_pool(pool_path, allow_incomplete):
    meta_path = Path(str(pool_path).replace(".jsonl", ".meta.json"))
    if not meta_path.exists():
        sys.exit(f"refusing to measure: {meta_path.name} not found")
    meta = json.loads(meta_path.read_text())
    digest = sha256_file(pool_path)
    if meta.get("pool_sha256") != digest:
        sys.exit("refusing to measure: the pool file does not match the hash recorded in "
                 f"{meta_path.name}, so they come from different 1A runs. Re-run 1A.")
    problems = []
    if meta.get("complete") is not True:
        problems.append(f"1A metadata says complete={meta.get('complete')!r}")
    if meta.get("truncated_member_lists"):
        problems.append(f"{len(meta['truncated_member_lists'])} truncated member lists")
    if problems and allow_incomplete:
        print("WARNING (--allow-incomplete-pool): " + "; ".join(problems), flush=True)
        problems = []
    return digest, problems


def load_existing(path):
    rows = {}
    if path.exists():
        for line in open(path, encoding="utf-8"):
            try:
                r = json.loads(line)
                rows[r["pageid"]] = r
            except (json.JSONDecodeError, KeyError):
                pass
    return rows


def is_error(row):
    return str(row.get("pv_status", "")).startswith("error")


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent
    ap.add_argument("--pool", default=str(here / "data" / "phase1a_pool.jsonl"))
    ap.add_argument("--out", default=str(here / "data" / "phase1b_popularity.jsonl"))
    ap.add_argument("--limit", type=int, default=0,
                    help="measure only the first N pool articles (smoke test); the "
                         "metadata then records complete=false")
    ap.add_argument("--aliases", action="store_true",
                    help="also measure the redirect titles 1A happened to find, as "
                         "observed_alias_pageviews. Auxiliary, never part of P")
    ap.add_argument("--workers", type=int, default=2,
                    help="concurrent requests; the request RATE is set by ratelimit.py, "
                         "so workers only hide latency")
    ap.add_argument("--rate-rest", type=float, default=0,
                    help="requests/s to the pageviews host; 0 keeps the default (2.0)")
    ap.add_argument("--shuffle-seed", type=int, default=42,
                    help="measure in a fixed-seed random order, so a partial file is a "
                         "random sample of the pool; 0 keeps pool order")
    ap.add_argument("--progress-every", type=int, default=25, metavar="N")
    ap.add_argument("--allow-incomplete-pool", action="store_true",
                    help="measure a pool 1A did not finish cleanly (recorded in the meta)")
    args = ap.parse_args()
    rates = configure(rest=args.rate_rest or None)
    print(f"rate limits: {rates}  workers: {max(1, args.workers)}", flush=True)

    out_path, pool_path = Path(args.out), Path(args.pool)
    state_path = Path(str(out_path).replace(".jsonl", ".state.json"))
    meta_path = Path(str(out_path).replace(".jsonl", ".meta.json"))

    pool_sha, problems = check_pool(pool_path, args.allow_incomplete_pool)
    if problems:
        sys.exit("refusing to measure: " + "; ".join(problems)
                 + ". Finish 1A first, or pass --allow-incomplete-pool.")

    settings = {"schema": SCHEMA, "window": [START, END], "pool": pool_path.name,
                "pool_sha256": pool_sha, "aliases": bool(args.aliases)}
    if state_path.exists():
        prev = json.loads(state_path.read_text())
        diff = {k: (prev.get(k), v) for k, v in settings.items() if prev.get(k) != v}
        if diff:
            sys.exit("refusing to resume: settings differ from the previous run.\n"
                     + "\n".join(f"  {k}: was {a!r}, now {b!r}" for k, (a, b) in diff.items())
                     + f"\nDelete {out_path.name} and {state_path.name} to start fresh.")
    elif out_path.exists():
        sys.exit(f"refusing to resume: {out_path.name} exists without {state_path.name}, so "
                 "the settings it was measured under are unknown. Delete it to start fresh.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(state_path, json.dumps(settings, indent=2))

    pool = [json.loads(l) for l in open(pool_path, encoding="utf-8")]
    if args.limit:
        pool = pool[:args.limit]
    pool_ids = {r["pageid"] for r in pool}

    existing = load_existing(out_path)
    done = {pid for pid, r in existing.items() if not is_error(r)}
    todo = [r for r in pool if r["pageid"] not in done]
    print(f"pool {len(pool)} | already measured {len(done & pool_ids)} | retrying "
          f"{sum(1 for p, r in existing.items() if is_error(r) and p in pool_ids)} errors "
          f"| to do {len(todo)}", flush=True)
    if args.shuffle_seed:
        random.Random(args.shuffle_seed).shuffle(todo)

    def measure(rec):
        series, status = monthly_series(rec["title"])
        observed_months = {m["month"] for m in series}
        missing = [m for m in EXPECTED_MONTHS if m not in observed_months]
        created, cerr = None, None
        if status in ("partial_window", "no_data"):
            created, cerr = first_revision(rec["pageid"])
            status = f"error:creation:{cerr}" if cerr else classify(status, missing, created)
        row = {**rec,
               "schema": SCHEMA,
               "measured_utc": datetime.now(timezone.utc).isoformat(),
               "monthly_pageviews": series,
               "n_months": len(series),
               "missing_months": missing,
               **popularity_fields(series, status),
               "creation_date": created,
               "creation_error": cerr,
               "pv_status": status,
               "pv_window": f"{START}-{END}"}
        if args.aliases:
            tot, errs = 0, {}
            for a in rec.get("aliases", []):
                s2, st2 = monthly_series(a)
                if st2.startswith("error") or st2 == "no_data":
                    errs[a] = st2
                tot += sum(m["views"] for m in s2)
            row["observed_alias_pageviews"], row["alias_errors"] = tot, errs
        else:
            row["observed_alias_pageviews"], row["alias_errors"] = None, None
        return row

    run_started = datetime.now(timezone.utc).isoformat()
    t0, n_run = time.time(), 0
    nw = max(1, args.workers)
    with open(out_path, "a", encoding="utf-8") as fh:
        with cf.ThreadPoolExecutor(max_workers=nw) as ex:
            batch = nw * 8
            for i in range(0, len(todo), batch):
                for row in ex.map(measure, todo[i:i + batch]):
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    fh.flush()
                    n_run += 1
                    if n_run % args.progress_every == 0:
                        el = time.time() - t0
                        rate = n_run / el
                        print(f"  {n_run}/{len(todo)} this run  {el/60:.1f}min  "
                              f"{rate:.2f}/s  eta {((len(todo)-n_run)/rate)/60:.0f}min  "
                              f"{brief()}", flush=True)

    final = load_existing(out_path)
    out_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in final.values())
    atomic_write_text(out_path, out_text)

    counts, missing_hist = {}, {}
    for r in final.values():
        st = "error" if is_error(r) else r.get("pv_status", "?")
        counts[st] = counts.get(st, 0) + 1
        if r.get("missing_months"):
            k = len(r["missing_months"])
            missing_hist[k] = missing_hist.get(k, 0) + 1
    all_pool_ids = {json.loads(l)["pageid"] for l in open(pool_path, encoding="utf-8")}
    unmeasured = len(all_pool_ids - set(final))
    error_rows = sum(1 for r in final.values() if is_error(r))
    complete = unmeasured == 0 and error_rows == 0
    valid = sum(1 for r in final.values() if r.get("pv_status") == "ok")

    prev_runs = []
    if meta_path.exists():
        try:
            prev_runs = json.loads(meta_path.read_text()).get("runs") or []
        except (json.JSONDecodeError, OSError):
            prev_runs = []
    this_run = {"started_utc": run_started,
                "ended_utc": datetime.now(timezone.utc).isoformat(),
                "rows_measured_this_run": n_run, "rows_in_file_after": len(final),
                "limit": args.limit or None, "workers": nw, "rate_limits": rates,
                "http": stats()}
    meta = {"phase": "1b", "schema": SCHEMA, "settings": settings,
            "complete": complete,
            "pool_articles": len(all_pool_ids), "unmeasured_pool_articles": unmeasured,
            "error_rows": error_rows,
            "valid_primary_rows": valid,
            "valid_primary_share": round(valid / len(final), 4) if final else None,
            "runs": prev_runs + [this_run],
            "shuffle_seed": args.shuffle_seed,
            "pv_window": [START, END], "n_years": N_YEARS,
            "expected_months": list(EXPECTED_MONTHS),
            "n_rows": len(final),
            "output_sha256": hashlib.sha256(out_text.encode("utf-8")).hexdigest(),
            "pv_status_counts": counts,
            "rows_by_missing_month_count": dict(sorted(missing_hist.items())),
            "creation_lookups": sum(1 for r in final.values()
                                    if r.get("creation_date") or r.get("creation_error")),
            "primary_metric": ("mean_annual_pageviews = total_pageviews_5y / 5, canonical "
                               "article, complete 60-month window only; analysis variable "
                               "log10_mean_annual = log10(1 + P)")}
    atomic_write_text(meta_path, json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"\n{len(final)} rows -> {out_path}")
    print(f"status: {counts}")
    print(f"valid 60-month rows (primary P defined): {valid}/{len(final)}")
    if not complete:
        sys.exit(f"incomplete: {unmeasured} pool articles unmeasured, {error_rows} error "
                 "rows. Re-run to retry them.")


if __name__ == "__main__":
    main()
