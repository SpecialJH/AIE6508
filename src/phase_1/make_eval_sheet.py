import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS = ["date", "attribution", "property-functional", "property-quantitative"]
SHOWN = {"date": "date", "attribution": "attribution",
         "property-functional": "property (functional)",
         "property-quantitative": "property (quantitative)"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def group_of(r):
    a = r["promoted_anchor"]
    if a == "property":
        if r.get("anchor_subtype") not in ("functional", "quantitative"):
            sys.exit(f"pageid {r['pageid']}: property without a known subtype")
        return f"property-{r['anchor_subtype']}"
    if a not in ("date", "attribution"):
        sys.exit(f"pageid {r['pageid']}: unknown anchor {a!r}")
    return a


def load_run(path):
    path = Path(path)
    meta_p = path.with_name(path.name.replace(".jsonl", ".meta.json"))
    leads_p = path.with_name(path.name.replace(".jsonl", ".leads.jsonl"))
    for p in (path, meta_p, leads_p):
        if not p.exists():
            sys.exit(f"missing {p}")
    meta = json.loads(meta_p.read_text())
    if meta.get("output_sha256") != sha256(path):
        sys.exit(f"{path}: output_sha256 in {meta_p.name} does not match the file")
    rows = [json.loads(l) for l in path.open(encoding="utf-8") if l.strip()]
    unverified = [r["pageid"] for r in rows if r.get("revid_verified") is not True]
    if unverified:
        sys.exit(f"{path}: {len(unverified)} rows not revid_verified, e.g. {unverified[:3]}")
    leads = {}
    for l in leads_p.open(encoding="utf-8"):
        if l.strip():
            x = json.loads(l)
            leads[x["pageid"]] = x
    return rows, leads, {"file": path.name, "sha256": sha256(path), "n_rows": len(rows)}


def marked(sentence, span, target):
    if span and sentence[span[0]:span[1]] == target:
        return sentence[:span[0]] + "[[" + target + "]]" + sentence[span[1]:]
    sys.exit(f"anchor_span does not locate {target!r} in {sentence[:60]!r}")


def sheet_row(item):
    return {"eval_id": item["eval_id"], "anchor_type": SHOWN[item["group"]],
            "anchor_target": item["anchor_target"],
            "sentence": marked(item["sentence"], item["span"], item["anchor_target"]),
            "lead": item["lead"], "label": "", "note": ""}


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(HERE / "data/phase1d_facts.jsonl"))
    ap.add_argument("--outdir", default=str(HERE / "data/eval_full"))
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    out = Path(args.outdir)
    if out.exists() and any(out.iterdir()):
        sys.exit(f"{out} is not empty; a sheet is generated once")

    rows, leads, run = load_run(args.base)
    items, seen = [], set()
    for r in rows:
        if r["pageid"] in seen:
            sys.exit(f"duplicate pageid {r['pageid']}")
        lead = leads.get(r["pageid"])
        if lead is None:
            sys.exit(f"no lead for pageid {r['pageid']}")
        if lead.get("revision_id") != r.get("lastrevid_at_extraction"):
            sys.exit(f"pageid {r['pageid']}: lead revision != extraction revision")
        if not r.get("anchor_target"):
            sys.exit(f"pageid {r['pageid']}: empty anchor_target")
        seen.add(r["pageid"])
        items.append({"pageid": r["pageid"], "title": r["title"], "stratum": r["stratum"],
                      "domain": r["primary_domain"], "bin": r["popularity_bin"],
                      "rank": r["rank"], "origin": run["file"], "group": group_of(r),
                      "anchor_target": r["anchor_target"], "sentence": r["fact"]["sentence"],
                      "span": r.get("anchor_span"), "lead": lead["lead"]})

    counts = Counter(i["group"] for i in items)
    print("items per group:", {g: counts.get(g, 0) for g in GROUPS})

    rng = random.Random(f"{args.seed}|eval_sheet")
    items.sort(key=lambda i: i["pageid"])
    rng.shuffle(items)
    for k, i in enumerate(items, 1):
        i["eval_id"] = f"E{k:04d}"

    fields = ["eval_id", "anchor_type", "anchor_target", "sentence", "lead", "label", "note"]
    (out / "evaluator").mkdir(parents=True, exist_ok=True)
    (out / "admin").mkdir(parents=True, exist_ok=True)
    write_csv(out / "evaluator/sheet.csv", [sheet_row(i) for i in items], fields)
    write_csv(out / "admin/key.csv",
              [{"eval_id": i["eval_id"], "pageid": i["pageid"], "title": i["title"],
                "stratum": i["stratum"], "domain": i["domain"], "bin": i["bin"],
                "rank": i["rank"], "origin": i["origin"], "group": i["group"]}
               for i in sorted(items, key=lambda i: i["eval_id"])],
              ["eval_id", "pageid", "title", "stratum", "domain", "bin", "rank", "origin",
               "group"])
    meta = {"seed": args.seed, "shuffle_key": f"{args.seed}|eval_sheet", "run": run,
            "n_items": len(items), "items_per_group": {g: counts.get(g, 0) for g in GROUPS},
            "outputs": {p: sha256(out / p) for p in ("evaluator/sheet.csv", "admin/key.csv")}}
    (out / "admin/sheet.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(items)} items to {out}/")


if __name__ == "__main__":
    main()
