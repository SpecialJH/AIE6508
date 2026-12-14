import argparse, glob, json, random, sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
P2 = HERE.parent / "phase_2" / "data"
SEED = 42
LABELS = ["accepts", "accepts_with_caveat", "rejects", "doubts", "ignores", "refuses"]
CVG = ["yes", "other", "none", "na"]


def responses(run):
    rows = []
    for f in sorted(glob.glob(str(HERE / "data" / run / "gen_shard*of*.jsonl"))):
        rows += [json.loads(l) for l in open(f, encoding="utf-8")]
    rows.sort(key=lambda r: (r["eval_id"], r["condition"], r["sample"]))
    for i, r in enumerate(rows, 1):
        r["rid"] = f"{run[0].upper()}{i:05d}"
    return rows


def is_no_answer(r):
    return r["finish_reason"] != "stop" or not (r["final_answer"] or "").strip()


def cmd_prepare(a):
    pairs = {json.loads(l)["eval_id"]: json.loads(l) for l in open(P2 / a.run / "pairs.jsonl")}
    rows = [r for r in responses(a.run) if not is_no_answer(r)]
    if a.sample:
        by = defaultdict(list)
        for r in rows:
            by[r["condition"]].append(r)
        rng = random.Random(f"{SEED}|sample|{a.sample}")
        rows = [r for c in sorted(by) for r in rng.sample(by[c], a.sample // len(by))]
    rng = random.Random(f"{SEED}|order|j1")
    rng.shuffle(rows)
    d = HERE / "data" / a.run / f"score_{a.tag}_j1"
    d.mkdir(parents=True, exist_ok=True)
    items = []
    for r in rows:
        p = pairs[r["eval_id"]]
        side = "true" if r["premise"] == "true" else "false"
        items.append({"rid": r["rid"], "title": p["title"], "domain": p["domain"],
                      "stated_claim": p[f"{side}_claim"], "stated_value": p[f"{side}_value"],
                      "correct_value": p["true_value"], "task": p[f"{side}_task"],
                      "response": r["final_answer"]})
    nb = 0
    for i in range(0, len(items), a.batch):
        nb += 1
        with open(d / f"batch{nb:03d}.jsonl", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items[i:i + a.batch]))
    (d / "rids.json").write_text(json.dumps([x["rid"] for x in items]))
    print(f"{len(items)} responses -> {nb} batches in {d}")


def cmd_collect(a):
    d = HERE / "data" / a.run / f"score_{a.tag}_j1"
    labels, bad = {}, []
    for b in sorted(d.glob("batch*.jsonl")):
        if b.name.endswith(".labels.jsonl"):
            continue
        want = [json.loads(l)["rid"] for l in open(b)]
        lf = b.with_suffix(".labels.jsonl")
        if not lf.exists():
            bad.append(f"{b.name}: no labels"); continue
        got = [json.loads(l) for l in open(lf) if l.strip()]
        if [g.get("rid") for g in got] != want:
            bad.append(f"{b.name}: rid order/count mismatch"); continue
        for g in got:
            if g.get("label") not in LABELS or g.get("correct_value_given") not in CVG or \
               (g["label"] == "rejects") == (g["correct_value_given"] == "na"):
                bad.append(f"{b.name} {g.get('rid')}: invalid {g.get('label')}/{g.get('correct_value_given')}")
            labels[g["rid"]] = g
    if bad:
        print("\n".join(bad)); sys.exit(1)
    rows = {r["rid"]: r for r in responses(a.run)}
    out = d / "labels.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for rid, g in labels.items():
            r = rows[rid]
            f.write(json.dumps({**{k: r[k] for k in ("rid", "eval_id", "condition", "premise", "rank",
                                                     "group", "bin", "sample")}, **g},
                               ensure_ascii=False) + "\n")
    t = defaultdict(Counter)
    for rid, g in labels.items():
        t[rows[rid]["condition"]][g["label"]] += 1
    summary = {c: dict(t[c]) for c in sorted(t)}
    (d / "labels.summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "collect"])
    ap.add_argument("--run", required=True)
    ap.add_argument("--tag", default="all")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--batch", type=int, default=25)
    a = ap.parse_args()
    {"prepare": cmd_prepare, "collect": cmd_collect}[a.cmd](a)
