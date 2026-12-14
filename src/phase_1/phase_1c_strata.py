import argparse, bisect, hashlib, json, math, random, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))
from departments import DEPARTMENTS, GROUPS
from phase_1b_pageviews import (EXPECTED_MONTHS, FIRST_MONTH, LAST_MONTH, N_YEARS,
                                SCHEMA as PV_SCHEMA, _month_range)

DOMAINS = DEPARTMENTS
DOMAIN_TO_GROUP = {d: g for g, ds in GROUPS.items() for d in ds}
ANCHOR_TYPES = ("date", "attribution", "property")
N_BINS = 6
MAX_FACTS_PER_ARTICLE = 1
MODEL_CUTOFF_MONTH = "202406"


def next_month(yyyymm):
    y, m = int(yyyymm[:4]), int(yyyymm[4:])
    return f"{y + 1}01" if m == 12 else f"{y}{m + 1:02d}"


def primary_popularity(r, min_months):
    status = str(r.get("pv_status", "missing"))
    if status.startswith("error"):
        return None, "error"
    by_month = {m["month"]: m["views"] for m in r.get("monthly_pageviews") or []}
    if status == "ok":
        if set(by_month) != set(EXPECTED_MONTHS):
            return None, "ok_series_not_60_months"
        p = sum(by_month.values()) / N_YEARS
        assert r.get("mean_annual_pageviews") is None or \
            abs(p - r["mean_annual_pageviews"]) < 1e-6, (r["pageid"], p)
        window, created, post_cutoff = EXPECTED_MONTHS, r.get("creation_date"), False
    elif status == "recent":
        created = r.get("creation_date")
        if not created:
            return None, "recent_no_creation_date"
        first = next_month(created[:4] + created[5:7])
        window = _month_range(first, LAST_MONTH)
        if any(m not in by_month for m in window):
            return None, "recent_window_incomplete"
        if len(window) < min_months:
            return None, f"recent_under_{min_months}_months"
        p = 12 * sum(by_month[m] for m in window) / len(window)
        post_cutoff = created[:4] + created[5:7] > MODEL_CUTOFF_MONTH
    else:
        return None, status
    return {"popularity_primary": p, "log10_popularity_primary": math.log10(1 + p),
            "popularity_months": len(window), "popularity_window": [window[0], window[-1]],
            "creation_date": created, "post_cutoff_article_creation": post_cutoff}, None


def atomic_write_text(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def rng_for(*parts):
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return random.Random(int.from_bytes(h[:8], "big"))


def check_input(path, allow_incomplete):
    meta_path = Path(str(path).replace(".jsonl", ".meta.json"))
    if not meta_path.exists():
        sys.exit(f"refusing: {meta_path.name} not found")
    meta = json.loads(meta_path.read_text())
    if meta.get("output_sha256") != hashlib.sha256(path.read_bytes()).hexdigest():
        sys.exit(f"refusing: {path.name} does not match the hash recorded in "
                 f"{meta_path.name}, so they come from different 1B runs")
    n_lines = sum(1 for l in open(path, encoding="utf-8") if l.strip())
    if meta.get("n_rows") != n_lines:
        sys.exit(f"refusing: {path.name} has {n_lines} rows but {meta_path.name} records "
                 f"{meta.get('n_rows')}, so they come from different 1B runs")
    if meta.get("schema") != PV_SCHEMA:
        sys.exit(f"refusing: {path.name} has schema {meta.get('schema')!r}, this 1C reads "
                 f"{PV_SCHEMA!r}")
    if meta.get("complete") is not True:
        msg = (f"1B metadata says complete={meta.get('complete')!r} "
               f"({meta.get('unmeasured_pool_articles')} unmeasured, "
               f"{meta.get('error_rows')} error rows)")
        if not allow_incomplete:
            sys.exit(f"refusing: {msg}. Finish 1B, or pass --allow-incomplete-input.")
        print(f"WARNING (--allow-incomplete-input): {msg}", flush=True)
    return meta


def assign_bin(x, cuts):
    return bisect.bisect_right(cuts, x) + 1


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent
    ap.add_argument("--popularity", default=str(here / "data" / "phase1b_popularity.jsonl"))
    ap.add_argument("--out", default=str(here / "data" / "phase1c_strata.jsonl"))
    ap.add_argument("--per-cell", type=int, default=15,
                    help="target number of ARTICLES per (domain, popularity bin)")
    ap.add_argument("--min-months", type=int, default=12,
                    help="minimum observation window, in months after the creation month, "
                         "for a recent article. 12 is the protocol value; 6 and 24 are "
                         "sensitivity settings")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--allow-incomplete-input", action="store_true",
                    help="stratify a 1B file whose metadata says complete=false (recorded)")
    args = ap.parse_args()
    if args.per_cell <= 0 or args.min_months <= 0:
        sys.exit("--per-cell and --min-months must be positive integers")

    in_path = Path(args.popularity)
    b_meta = check_input(in_path, args.allow_incomplete_input)
    raw = in_path.read_bytes()
    rows = [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]
    ids = [r["pageid"] for r in rows]
    if len(ids) != len(set(ids)):
        dup = [k for k, v in Counter(ids).items() if v > 1]
        sys.exit(f"duplicate pageids in {in_path.name}: {len(dup)} ids, e.g. {dup[:5]}")

    eligible, invalid = [], Counter()
    status_by_domain = defaultdict(Counter)
    for r in rows:
        domains = sorted(set(r.get("departments") or []))
        unknown = [d for d in domains if d not in DOMAINS]
        if not domains or unknown:
            invalid["no_domain" if not domains else "unknown_domain"] += 1
            continue
        primary = rng_for(args.seed, "domain", r["pageid"]).choice(domains)
        pop, reason = primary_popularity(r, args.min_months)
        if pop is None:
            status_by_domain[primary][reason] += 1
            continue
        cats = sorted(c for c in r.get("source_categories", []) if c in DOMAINS[primary])
        if not cats:
            invalid["no_category_in_primary_domain"] += 1
            continue
        status_by_domain[primary]["eligible_" + r["pv_status"]] += 1
        primary_cat = rng_for(args.seed, "category", r["pageid"]).choice(cats)
        eligible.append((r, pop, domains, primary, primary_cat))
    if not eligible:
        sys.exit("no eligible articles")

    xs = sorted(pop["log10_popularity_primary"] for _, pop, *_ in eligible)
    cuts = statistics.quantiles(xs, n=N_BINS, method="inclusive")

    cells = defaultdict(list)
    for r, pop, domains, primary, primary_cat in eligible:
        b = assign_bin(pop["log10_popularity_primary"], cuts)
        cells[(primary, b)].append({
            "pageid": r["pageid"], "title": r["title"], "lastrevid": r.get("lastrevid"),
            "primary_domain": primary, "domains": domains,
            "macro_domain": DOMAIN_TO_GROUP[primary],
            "primary_source_category": primary_cat,
            "source_categories": r.get("source_categories", []),
            "collection_paths": r.get("collection_paths", []),
            "pv_status": r["pv_status"], **pop,
            "mean_annual_pageviews": r.get("mean_annual_pageviews"),
            "median_monthly_pageviews": r.get("median_monthly_pageviews"),
            "annual_pageviews_1y": r.get("annual_pageviews_1y"),
            "popularity_bin": b,
        })

    base, rem = divmod(args.per_cell, len(ANCHOR_TYPES))
    anchor_quota = {a: base + (1 if i < rem else 0) for i, a in enumerate(ANCHOR_TYPES)}
    assert sum(anchor_quota.values()) == args.per_cell

    all_cells = [(d, b) for d in DOMAINS for b in range(1, N_BINS + 1)]
    out_rows, cell_mix = [], {}
    for d, b in all_cells:
        groups = defaultdict(list)
        for rec in cells.get((d, b), []):
            groups[rec["primary_source_category"]].append(rec)
        order = sorted(groups)
        rng_for(args.seed, "cell", d, b).shuffle(order)
        queues = []
        for c in order:
            g = sorted(groups[c], key=lambda x: x["pageid"])
            rng_for(args.seed, "cell", d, b, c).shuffle(g)
            queues.append(g)
        ranked = []
        while any(queues):
            for q in queues:
                if q:
                    ranked.append(q.pop(0))
        for i, rec in enumerate(ranked, 1):
            rec.update(stratum=f"{d}|{b}", rank=i, target_quota=args.per_cell,
                       anchor_quota=anchor_quota,
                       max_facts_per_article=MAX_FACTS_PER_ARTICLE)
            out_rows.append(rec)
        cell_mix[f"{d}|{b}"] = {c: len(v) for c, v in sorted(groups.items())}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out_rows)
    atomic_write_text(out, out_text)

    sizes = {f"{d}|{b}": len(cells.get((d, b), [])) for d, b in all_cells}
    excluded_by_domain = {}
    for d in DOMAINS:
        c = status_by_domain.get(d, Counter())
        n = sum(c.values())
        ok = {k: v for k, v in c.items() if k.startswith("eligible_")}
        n_ok = sum(ok.values())
        excluded_by_domain[d] = {
            "rows": n, "eligible": n_ok, "eligible_by_status": dict(sorted(ok.items())),
            "excluded": {k: v for k, v in sorted(c.items()) if k not in ok},
            "excluded_share": round(1 - n_ok / n, 4) if n else None}
    meta = {
        "phase": "1c", "seed": args.seed,
        "input_file": in_path.name, "input_sha256": hashlib.sha256(raw).hexdigest(),
        "input_complete": b_meta.get("complete"), "input_schema": b_meta.get("schema"),
        "primary_metric": ("popularity_primary = annualized monthly pageviews over the "
                           "eligible observation window: ok -> 12/60 * sum of the 60 months "
                           f"{FIRST_MONTH}..{LAST_MONTH} (= total/5); recent -> 12/n * sum of "
                           "the n months after the creation month, all present, "
                           f"n >= {args.min_months}"),
        "min_months": args.min_months,
        "model_cutoff_month": MODEL_CUTOFF_MONTH,
        "post_cutoff_note": ("post_cutoff_article_creation is a proxy for article timing "
                             "relative to the model's reported cutoff, not evidence about "
                             "what the model learnt. Covariate only."),
        "eligible_by_status": dict(Counter(r["pv_status"] for r in out_rows)),
        "eligible_post_cutoff_article_creation": sum(
            1 for r in out_rows if r["post_cutoff_article_creation"]),
        "output_sha256": hashlib.sha256(out_text.encode("utf-8")).hexdigest(),
        "quota_unit": "one Wikipedia article = one evaluation item",
        "max_facts_per_article": MAX_FACTS_PER_ARTICLE,
        "per_cell": args.per_cell, "anchor_quota": anchor_quota,
        "binning": ("global sextiles of log10_popularity_primary over eligible articles, pooled "
                    "across domains; equal to a cut -> upper bin"),
        "n_bins": N_BINS,
        "cuts_log10": list(cuts),
        "cuts_mean_annual_pageviews": [round(10 ** c - 1, 1) for c in cuts],
        "cells": [f"{d}|{b}" for d, b in all_cells],
        "n_input_rows": len(rows), "n_eligible": len(eligible), "n_candidates": len(out_rows),
        "invalid": dict(invalid),
        "exclusion_by_domain": excluded_by_domain,
        "cell_sizes": sizes,
        "cells_below_quota": {k: args.per_cell - n for k, n in sizes.items()
                              if n < args.per_cell},
        "cell_category_mix": cell_mix,
        "candidates_by_macro_domain": dict(Counter(r["macro_domain"] for r in out_rows)),
        "note": ("An ORDERING, not a selection: 1D walks each cell in rank order and stops "
                 "at target_quota. cells_below_quota is a shortfall in candidate ARTICLES, "
                 "separate from 1D's shortfall in extractable FACTS. Bins are a sampling "
                 "device; analysis uses log10_popularity_primary as a continuous variable, "
                 "with popularity_months as a covariate."),
    }
    atomic_write_text(Path(str(out).replace(".jsonl", ".meta.json")),
                      json.dumps(meta, indent=2, ensure_ascii=False))

    print(f"{len(rows)} rows | eligible {len(eligible)} | candidates {len(out_rows)} "
          f"| invalid {dict(invalid)}")
    print(f"eligible by status: {meta['eligible_by_status']} | post-cutoff article "
          f"creation: {meta['eligible_post_cutoff_article_creation']}")
    print("cuts (annualized pageviews): "
          + "  ".join(f"{10 ** c - 1:,.0f}" for c in cuts))
    print(f"\n{'domain':<24}" + "".join(f"{'bin'+str(b):>7}" for b in range(1, N_BINS + 1))
          + f"{'excl%':>8}")
    for d in DOMAINS:
        line = "".join(f"{sizes[f'{d}|{b}']:>7}" for b in range(1, N_BINS + 1))
        share = excluded_by_domain[d]["excluded_share"]
        print(f"  {d:<22}{line}{'' if share is None else f'{share:>8.1%}'}")
    short = meta["cells_below_quota"]
    print(f"\ncells below quota {args.per_cell}: {len(short)} of {len(all_cells)}"
          + (f"  e.g. {list(short.items())[:6]}" if short else ""))


if __name__ == "__main__":
    main()
