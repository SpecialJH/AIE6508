import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

LABELS = ["unusable", "wrong_type", "span_wrong", "correct"]
GROUPS = ["date", "attribution", "property-functional", "property-quantitative"]
N_JUDGES = 3


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(rows)


def majority(labels):
    lab, cnt = Counter(labels).most_common(1)[0]
    return lab if cnt >= 2 else None


def cmd_prepare(ev, args):
    sheet = read_csv(ev / "evaluator/sheet.csv")
    jd = ev / "judges"
    if jd.exists() and any(jd.iterdir()):
        sys.exit(f"{jd} is not empty")
    jd.mkdir(parents=True)
    items = [{k: r[k] for k in ("eval_id", "anchor_type", "anchor_target", "sentence",
                                "lead")} for r in sheet]
    batches = {}
    for j in range(1, N_JUDGES + 1):
        order = sorted(items, key=lambda x: x["eval_id"])
        random.Random(f"{args.seed}|judge{j}").shuffle(order)
        for b in range(0, len(order), args.batch_size):
            p = jd / f"judge{j}_batch{b // args.batch_size + 1:02d}.jsonl"
            p.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n"
                                 for x in order[b:b + args.batch_size]), encoding="utf-8")
            batches[p.name] = sha256(p)
    meta = {"sheet_sha256": sha256(ev / "evaluator/sheet.csv"),
            "guide_sha256": sha256(Path(__file__).resolve().parent / "JUDGE_1D.md"),
            "script_sha256": sha256(Path(__file__)), "seed": args.seed,
            "batch_size": args.batch_size, "n_items": len(items), "batches": batches}
    (ev / "admin/judges.prepare.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"{len(items)} items x {N_JUDGES} judges -> {len(batches)} batches in {jd}/")


def load_judges(ev, ids):
    out = {}
    for j in range(1, N_JUDGES + 1):
        lab = {}
        for p in sorted((ev / "judges").glob(f"judge{j}_batch*.labels.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                x = json.loads(line)
                if x.get("label") not in LABELS:
                    sys.exit(f"{p.name}: invalid label {x.get('label')!r} for {x.get('eval_id')}")
                if x["eval_id"] in lab:
                    sys.exit(f"judge {j}: {x['eval_id']} labelled twice")
                lab[x["eval_id"]] = x["label"]
        missing, extra = ids - set(lab), set(lab) - ids
        if missing or extra:
            sys.exit(f"judge {j}: {len(missing)} items missing, {len(extra)} unknown "
                     f"(e.g. {sorted(missing)[:3]} {sorted(extra)[:3]})")
        out[j] = lab
    return out


def summarise(items):
    return {"n": len(items), "unanimous_correct": sum(i["unanimous_correct"] for i in items),
            "majority_labels": dict(Counter(i["majority"] or "no_majority" for i in items))}


def cmd_aggregate(ev, args):
    key = {r["eval_id"]: r for r in read_csv(ev / "admin/key.csv")}
    judges = load_judges(ev, set(key))
    items = []
    for e, r in sorted(key.items()):
        labels = [judges[j][e] for j in range(1, N_JUDGES + 1)]
        items.append({"eval_id": e, "group": r["group"], "origin": r["origin"],
                      "labels": labels, "majority": majority(labels),
                      "unanimous_correct": labels.count("correct") == N_JUDGES})
    groups = {g: summarise([i for i in items if i["group"] == g]) for g in GROUPS}
    out = {"labels_sha256": {p.name: sha256(p) for p in sorted((ev / "judges").glob("*.labels.jsonl"))},
           "groups": groups}
    (ev / "admin/judges.summary.json").write_text(json.dumps(out, indent=2) + "\n")
    write_csv(ev / "admin/judges.items.csv",
              [{**{k: i[k] for k in ("eval_id", "group", "origin", "majority",
                                     "unanimous_correct")},
                **{f"judge{j}": i["labels"][j - 1] for j in range(1, N_JUDGES + 1)}}
               for i in items],
              ["eval_id", "group", "origin", "majority", "unanimous_correct"]
              + [f"judge{j}" for j in range(1, N_JUDGES + 1)])
    for g, v in groups.items():
        print(f"{g:24s} n={v['n']:4d}  unanimous correct {v['unanimous_correct']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "aggregate"])
    ap.add_argument("--evaldir", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--batch-size", type=int, default=40)
    args = ap.parse_args()
    ev = Path(args.evaldir)
    {"prepare": cmd_prepare, "aggregate": cmd_aggregate}[args.cmd](ev, args)


if __name__ == "__main__":
    main()
