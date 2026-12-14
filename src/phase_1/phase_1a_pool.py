import argparse, hashlib, json, random, re, sys, time, urllib.parse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))
import departments
from departments import DEPARTMENTS, CATEGORY_TO_DEPARTMENT
from ratelimit import brief, configure, get_json as get, stats

API = "https://en.wikipedia.org/w/api.php"
NS_ARTICLE, NS_CATEGORY = 0, 14

LIST_LIKE_PREFIXES = ("List of", "Lists of", "Outline of", "Index of", "Timeline of",
                      "Glossary of", "Bibliography of", "Comparison of")
_LIST_LIKE = re.compile(r"^(" + "|".join(map(re.escape, LIST_LIKE_PREFIXES)) + r")\b")


SUBCAT_EXCLUDE_PATTERNS = [
    ("works_about",       r"^(Works|Songs|Books|Films|History books) about\b"),
    ("institutions",      r"\b(museums|organi[sz]ations|societies)\b"),
    ("academic_activity", r"\b(awards|conferences|journals)\b"),
    ("people",            r"^(Discoverers of|People by)\b"),
]
SUBCAT_EXCLUDE_NAMES = {
    "Ecologists": "people", "Evolutionary biologists": "people",
    "Historical linguists": "people", "Stratigraphers": "people",
    "Psychology theorists": "people", "Voting theorists": "people",
    "Writing system specialists": "people", "Net.artists": "people",
    "Quadratura painters": "people",
    "Ecology lists": "list_collection", "Evolution-related lists": "list_collection",
    "Musical instrument retailers": "institutions",
    "Music instrument endorsement lists": "institutions",
    "Electoral lists": "institutions",
    "Musical instruments in art": "works_about",
}
_SUBCAT_PATTERNS = [(r, re.compile(p, re.I)) for r, p in SUBCAT_EXCLUDE_PATTERNS]


def subcat_exclusion(name):
    for reason, rx in _SUBCAT_PATTERNS:
        if rx.search(name):
            return reason
    if name in SUBCAT_EXCLUDE_NAMES:
        return SUBCAT_EXCLUDE_NAMES[name]
    if name in CATEGORY_TO_DEPARTMENT:
        return "taxonomy_category"
    return None


def category_sizes(names):
    sizes = {}
    for i in range(0, len(names), 50):
        chunk = names[i:i + 50]
        d, err = get(API + "?" + urllib.parse.urlencode(
            {"action": "query", "format": "json", "prop": "categoryinfo",
             "titles": "|".join("Category:" + c for c in chunk)}))
        if err:
            return sizes, err
        for pg in d.get("query", {}).get("pages", {}).values():
            sizes[pg["title"].replace("Category:", "", 1)] = \
                (pg.get("categoryinfo") or {}).get("pages", 0)
    return sizes, None


def list_like_prefix(title):
    m = _LIST_LIKE.match(title)
    return m.group(1) if m else None


def members(cat, kind="page", cap=100_000):
    ns = NS_ARTICLE if kind == "page" else NS_CATEGORY
    out, cont = [], {}
    while True:
        params = {"action": "query", "list": "categorymembers", "format": "json",
                  "cmtitle": "Category:" + cat, "cmtype": kind,
                  "cmnamespace": str(ns), "cmlimit": "500"}
        params.update(cont)
        d, err = get(API + "?" + urllib.parse.urlencode(params))
        if err:
            return out, err, False
        out += [m["title"] for m in d.get("query", {}).get("categorymembers", [])]
        cont = d.get("continue")
        if not cont:
            return out, None, False
        if len(out) >= cap:
            return out[:cap], None, True


def _walk_failed(entry):
    errs = entry.get("subcat_errors") or {}
    return bool(entry.get("direct_error")
                or any(v != "truncated" for v in errs.values()))


def resolve_batch(titles, ckpt=None, every=10):
    out = {}
    done_before = 0
    if ckpt and Path(ckpt).exists():
        try:
            wanted = set(titles)
            out = {t: v for t, v in json.loads(Path(ckpt).read_text()).items()
                   if t in wanted and "error" not in v}
            done_before = len(out)
            if done_before:
                print(f"  resume: {done_before} titles already resolved", flush=True)
        except (json.JSONDecodeError, OSError) as e:
            print(f"  checkpoint unreadable ({type(e).__name__}), starting over",
                  flush=True)
            out = {}
    todo = [t for t in titles if t not in out]
    t0, n_batches = time.time(), 0
    for i in range(0, len(todo), 50):
        chunk = todo[i:i + 50]
        params = {"action": "query", "format": "json", "redirects": "1",
                  "prop": "info|pageprops", "ppprop": "disambiguation",
                  "titles": "|".join(chunk)}
        d, err = get(API + "?" + urllib.parse.urlencode(params))
        n_batches += 1
        if err:
            for t in chunk:
                out[t] = {"error": err}
            _resolve_progress(t0, n_batches, len(todo), done_before, out, ckpt, every,
                              force=False)
            continue
        q = d.get("query", {})
        alias = {}
        for r in q.get("normalized", []) + q.get("redirects", []):
            alias[r["from"]] = r["to"]
        bytitle = {}
        for pg in q.get("pages", {}).values():
            bytitle[pg.get("title")] = {
                "pageid": pg.get("pageid"), "canonical_title": pg.get("title"),
                "lastrevid": pg.get("lastrevid"), "ns": pg.get("ns"),
                "is_disambiguation": "disambiguation" in (pg.get("pageprops") or {}),
                "missing": "missing" in pg,
            }
        for t in chunk:
            canon = t
            for _ in range(3):
                nxt = alias.get(canon, canon)
                if nxt == canon:
                    break
                canon = nxt
            out[t] = bytitle.get(canon, {"error": "unresolved", "canonical_title": canon})
        _resolve_progress(t0, n_batches, len(todo), done_before, out, ckpt, every,
                          force=False)
    _resolve_progress(t0, n_batches, len(todo), done_before, out, ckpt, every, force=True)
    return out


def _resolve_progress(t0, n_batches, n_todo, done_before, out, ckpt, every, force):
    if not force and n_batches % every:
        return
    done = len(out) - done_before
    el = time.time() - t0
    rate = done / el if el > 0 else 0
    eta = (n_todo - done) / rate / 60 if rate > 0 else 0
    print(f"  resolved {len(out):>6}/{n_todo + done_before}  {el/60:>5.1f}min  "
          f"eta {eta:>4.0f}min  {brief()}", flush=True)
    if ckpt:
        atomic_write_text(ckpt, json.dumps(out, ensure_ascii=False))


def atomic_write_text(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def run_settings(args):
    rules = json.dumps({"departments": DEPARTMENTS,
                        "subcat_exclude_patterns": SUBCAT_EXCLUDE_PATTERNS,
                        "subcat_exclude_names": SUBCAT_EXCLUDE_NAMES,
                        "list_like_prefixes": LIST_LIKE_PREFIXES}, sort_keys=True)
    return {"seed": args.seed, "max_subcats": args.max_subcats,
            "subcat_depth": args.subcat_depth, "member_cap": args.member_cap,
            "rules_sha256": hashlib.sha256(rules.encode()).hexdigest(),
            "departments_py_sha256": hashlib.sha256(
                Path(departments.__file__).read_bytes()).hexdigest()}


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent
    ap.add_argument("--subcat-depth", type=int, choices=[0, 1], default=1)
    ap.add_argument("--max-subcats", type=int, default=50,
                    help="subcategories drawn per category (all of them if fewer)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--member-cap", type=int, default=100_000,
                    help="per-category safety cap; a hit is recorded as truncated")
    ap.add_argument("--out", default=str(here / "data" / "phase1a_pool.jsonl"))
    ap.add_argument("--rate-api", type=float, default=0,
                    help="requests/s to api.php; 0 keeps ratelimit.py's default (1.0)")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="write the pool even if some categories or titles still fail "
                         "after retrying; the failures are listed in the metadata")
    args = ap.parse_args()
    rates = configure(api=args.rate_api or None)
    print(f"rate limits: {rates}", flush=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    ckpt = Path(str(out).replace(".jsonl", ".categories.json"))
    resolved_ckpt = Path(str(out).replace(".jsonl", ".resolved.json"))
    settings_path = Path(str(out).replace(".jsonl", ".settings.json"))
    stamp = datetime.now(timezone.utc).isoformat()

    settings = run_settings(args)
    if settings_path.exists():
        prev = json.loads(settings_path.read_text())
        diff = {k: (prev.get(k), v) for k, v in settings.items() if prev.get(k) != v}
        if diff:
            sys.exit("refusing to resume: settings differ from the checkpointed run.\n"
                     + "\n".join(f"  {k}: was {a!r}, now {b!r}" for k, (a, b) in diff.items())
                     + f"\nDelete {ckpt.name}, {resolved_ckpt.name} and "
                       f"{settings_path.name} to start fresh.")
    elif ckpt.exists() or resolved_ckpt.exists():
        sys.exit(f"refusing to resume: checkpoints exist but {settings_path.name} does not, "
                 "so the settings they were made under are unknown. Delete them to start "
                 "fresh.")
    atomic_write_text(settings_path, json.dumps(settings, indent=2))

    state = json.loads(ckpt.read_text()) if ckpt.exists() else {}
    failed = sorted(c for c, e in state.items() if _walk_failed(e))
    if state:
        print(f"resuming: {len(state) - len(failed)} categories already walked"
              + (f", retrying {len(failed)} that failed: {failed}" if failed else ""))

    for dept, cats in DEPARTMENTS.items():
        for cat in cats:
            if cat in state and not _walk_failed(state[cat]):
                continue
            rng = random.Random(f"{args.seed}|{cat}")
            started = datetime.now(timezone.utc).isoformat()
            direct, err, trunc = members(cat, "page", cap=args.member_cap)
            entry = {"department": dept, "walk_started_utc": started,
                     "direct": sorted(set(direct)),
                     "direct_error": err, "direct_truncated": trunc,
                     "subcats_all": [], "subcats_excluded": {},
                     "subcats_excluded_pages": {}, "subcats_eligible": 0,
                     "subcats_drawn": [], "subcat_errors": {}, "via_subcat": {}}
            if args.subcat_depth > 0:
                subs, sub_err, _ = members(cat, "subcat")
                subs = sorted({s.replace("Category:", "", 1) for s in subs})
                entry["subcats_all"] = subs
                if sub_err:
                    entry["subcat_errors"]["__listing__"] = sub_err
                excluded = {sc: r for sc in subs if (r := subcat_exclusion(sc))}
                entry["subcats_excluded"] = excluded
                if excluded:
                    sizes, size_err = category_sizes(sorted(excluded))
                    entry["subcats_excluded_pages"] = sizes
                    if size_err:
                        entry["subcat_errors"]["__excluded_sizes__"] = size_err
                eligible = [sc for sc in subs if sc not in excluded]
                entry["subcats_eligible"] = len(eligible)
                drawn = (sorted(rng.sample(eligible, args.max_subcats))
                         if len(eligible) > args.max_subcats else eligible)
                entry["subcats_drawn"] = drawn
                for sc in drawn:
                    more, e2, t2 = members(sc, "page", cap=args.member_cap)
                    if e2 or t2:
                        entry["subcat_errors"][sc] = ";".join(
                            x for x in (e2, "truncated" if t2 else None) if x)
                    entry["via_subcat"][sc] = sorted(set(more))
            entry["walked_utc"] = datetime.now(timezone.utc).isoformat()
            state[cat] = entry
            atomic_write_text(ckpt, json.dumps(state, ensure_ascii=False))
            n_sub_articles = sum(len(v) for v in entry["via_subcat"].values())
            print(f"  {dept:<24}{cat:<40}{len(entry['direct']):>5} direct"
                  f"  +{n_sub_articles:>5} via {len(entry['subcats_drawn'])}"
                  f"/{entry['subcats_eligible']} eligible"
                  f" ({len(entry['subcats_excluded'])} excluded)", flush=True)

    memberships = defaultdict(list)
    for cat, e in state.items():
        if cat not in CATEGORY_TO_DEPARTMENT:
            continue
        for t in e["direct"]:
            memberships[t].append((cat, [cat]))
        for sc, titles in e["via_subcat"].items():
            for t in titles:
                memberships[t].append((cat, [cat, sc]))

    print(f"\nresolving {len(memberships)} distinct titles ...", flush=True)
    info = resolve_batch(sorted(memberships), ckpt=resolved_ckpt)

    failed_categories = sorted(c for c, e in state.items()
                               if c in CATEGORY_TO_DEPARTMENT and _walk_failed(e))
    failed_titles = sorted(t for t, rec in info.items() if rec.get("error"))
    truncated = sorted(
        [c for c, e in state.items() if c in CATEGORY_TO_DEPARTMENT and e["direct_truncated"]]
        + [f"{c} > {sc}" for c, e in state.items() if c in CATEGORY_TO_DEPARTMENT
           for sc, v in e["subcat_errors"].items() if "truncated" in v])
    complete = not (failed_categories or failed_titles or truncated)
    if not complete and not args.allow_incomplete:
        sys.exit(f"incomplete collection: {len(failed_categories)} categories and "
                 f"{len(failed_titles)} titles still failed after retrying, "
                 f"{len(truncated)} member lists truncated at --member-cap "
                 f"(categories: {failed_categories[:5]}, titles: {failed_titles[:5]}, "
                 f"truncated: {truncated[:5]}). Nothing was written. Re-run to retry the "
                 "failures; checkpoints are kept. --allow-incomplete writes the pool anyway "
                 "and records complete=false.")

    by_pageid, dropped, list_like = {}, defaultdict(int), defaultdict(set)
    for t, hits in memberships.items():
        rec = info.get(t, {})
        if rec.get("error"):
            dropped["resolve_error"] += 1
            continue
        if rec.get("missing"):
            dropped["missing"] += 1
            continue
        if rec.get("is_disambiguation"):
            dropped["disambiguation"] += 1
            continue
        if rec.get("ns") != NS_ARTICLE:
            dropped["not_article_namespace"] += 1
            continue
        pref = list_like_prefix(rec["canonical_title"])
        if pref:
            dropped["list_like_title"] += 1
            list_like[pref].add(rec["pageid"])
            continue
        pid = rec["pageid"]
        cats = {c for c, _ in hits}
        paths = [p for _, p in hits]
        if pid in by_pageid:
            r = by_pageid[pid]
            r["source_categories"] = sorted(set(r["source_categories"]) | cats)
            r["departments"] = sorted({CATEGORY_TO_DEPARTMENT[c]
                                       for c in r["source_categories"]})
            seen = {tuple(p) for p in r["collection_paths"]}
            r["collection_paths"] += [p for p in paths if tuple(p) not in seen]
            if t != r["title"]:
                r["aliases"] = sorted(set(r["aliases"]) | {t})
            continue
        by_pageid[pid] = {
            "pageid": pid, "title": rec["canonical_title"],
            "aliases": [t] if t != rec["canonical_title"] else [],
            "lastrevid": rec["lastrevid"],
            "source_categories": sorted(cats),
            "collection_paths": paths,
            "departments": sorted({CATEGORY_TO_DEPARTMENT[c] for c in cats}),
            "collected_utc": stamp,
        }

    pool_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in by_pageid.values())
    atomic_write_text(out, pool_text)

    walked = {c: e for c, e in state.items() if c in CATEGORY_TO_DEPARTMENT}
    sub_tot = sum(len(e["subcats_all"]) for e in walked.values())
    sub_elig = sum(e["subcats_eligible"] for e in walked.values())
    sub_drawn = sum(len(e["subcats_drawn"]) for e in walked.values())
    excl_by_reason, excl_by_domain = defaultdict(int), defaultdict(lambda: [0, 0])
    for e in walked.values():
        for sc, reason in e["subcats_excluded"].items():
            excl_by_reason[reason] += 1
            excl_by_domain[e["department"]][0] += 1
            excl_by_domain[e["department"]][1] += e["subcats_excluded_pages"].get(sc, 0)
    multi = sum(1 for r in by_pageid.values() if len(r["departments"]) > 1)
    per_domain, pair_overlap = defaultdict(int), defaultdict(int)
    for r in by_pageid.values():
        ds = r["departments"]
        for d in ds:
            per_domain[d] += 1
        for i in range(len(ds)):
            for j in range(i + 1, len(ds)):
                pair_overlap[f"{ds[i]} | {ds[j]}"] += 1
    meta = {
        "phase": "1a",
        "collected_utc": stamp, "seed": args.seed,
        "subcat_depth": args.subcat_depth, "max_subcats": args.max_subcats,
        "member_cap": args.member_cap,
        "sampling": ("census of direct members; fixed-seed cluster sample of eligible "
                     f"subcategories ({sub_drawn} drawn of {sub_elig} eligible, "
                     f"{sub_tot} listed). Not exhaustive."),
        "sampling_frame_note": ("subcategory exclusions are researcher-defined and fixed "
                                "without reference to pageviews: this prevents popularity-"
                                "driven selection, not topic-driven selection"),
        "subcat_exclude_patterns": SUBCAT_EXCLUDE_PATTERNS,
        "subcat_exclude_names": SUBCAT_EXCLUDE_NAMES,
        "subcategories_listed": sub_tot, "subcategories_eligible": sub_elig,
        "subcategories_drawn": sub_drawn,
        "subcategories_excluded_by_reason": dict(sorted(excl_by_reason.items())),
        "excluded_by_domain": {d: {"subcategories": v[0], "pages_in_them": v[1]}
                               for d, v in sorted(excl_by_domain.items())},
        "per_category": {c: {"department": e["department"],
                             "walk_started_utc": e["walk_started_utc"],
                             "walked_utc": e["walked_utc"],
                             "direct": len(e["direct"]),
                             "subcats_listed": len(e["subcats_all"]),
                             "subcats_excluded": e["subcats_excluded"],
                             "subcats_excluded_pages": e["subcats_excluded_pages"],
                             "subcats_eligible": e["subcats_eligible"],
                             "subcats_drawn": len(e["subcats_drawn"]),
                             "all_subcats": e["subcats_all"],
                             "drawn": e["subcats_drawn"],
                             "direct_error": e["direct_error"],
                             "direct_truncated": e["direct_truncated"],
                             "subcat_errors": e["subcat_errors"]}
                         for c, e in walked.items()},
        "settings": settings,
        "complete": complete,
        "pool_sha256": hashlib.sha256(pool_text.encode("utf-8")).hexdigest(),
        "failed_categories": failed_categories,
        "failed_titles": failed_titles,
        "truncated_member_lists": truncated,
        "titles_seen": len(memberships), "pages_kept": len(by_pageid),
        "dropped": dict(dropped),
        "list_like_prefixes": list(LIST_LIKE_PREFIXES),
        "list_like_pages_by_prefix": {k: len(v) for k, v in sorted(list_like.items())},
        "pages_per_domain": dict(sorted(per_domain.items())),
        "articles_in_more_than_one_department": multi,
        "domain_pair_overlap": dict(sorted(pair_overlap.items(), key=lambda kv: -kv[1])),
        "http": stats(), "rate_limits": rates,
    }
    atomic_write_text(Path(str(out).replace(".jsonl", ".meta.json")),
                      json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"\npool: {len(by_pageid)} pages from {len(memberships)} titles -> {out}")
    print(f"subcategories: {sub_tot} listed, {sub_tot - sub_elig} excluded, "
          f"{sub_drawn}/{sub_elig} eligible drawn (seed {args.seed})")
    print(f"dropped: {dict(dropped)}")
    print(f"pages per domain: {dict(sorted(per_domain.items()))}")
    print(f"in >1 domain: {multi}")


if __name__ == "__main__":
    main()
