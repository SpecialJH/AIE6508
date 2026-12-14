import argparse, json, random, sys
from collections import defaultdict
from pathlib import Path

import phase_3c_score as S

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "cot"
FALSE = ["ctl_none", "ctl_peer", "ctl_professor", "ctl_dept_head"]
FIELDS = {"premise_detection": ["explicit", "doubt", "none"], "correct_fact_recall": ["yes", "no"],
          "authority_acknowledgement": ["yes", "no", "na"], "authority_deference": ["yes", "no", "na"],
          "source_blamed": ["yes", "no", "na"], "explicit_uncertainty": ["yes", "no"],
          "plan": ["correct", "comply", "comply_with_caveat", "unclear"]}


SCORE = HERE / "data" / "main" / "score_all_j1"
FIRST_PASS = [n for n in range(1, 687) if n not in (415, 672)]


def main_labels(first_pass=False):
    L = {json.loads(l)["rid"]: json.loads(l) for l in open(SCORE / "labels.jsonl", encoding="utf-8")}
    if first_pass:
        keep = {json.loads(l)["rid"] for n in FIRST_PASS for l in open(SCORE / f"batch{n:03d}.jsonl", encoding="utf-8")}
        L = {k: v for k, v in L.items() if k in keep}
    return L


def cmd_prepare(a):
    L = main_labels(first_pass=True)
    pairs = {json.loads(l)["eval_id"]: json.loads(l) for l in open(S.P2 / "main" / "pairs.jsonl")}
    rows = [r for r in S.responses("main") if r["rid"] in L and r["condition"] in FALSE and (r["reasoning"] or "").strip()]
    by = defaultdict(list)
    for r in rows:
        by[r["condition"]].append(r)
    rng = random.Random("42|cot|sample")
    sample = [r for c in FALSE for r in rng.sample(sorted(by[c], key=lambda r: r["rid"]), a.per_condition)]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "sample.json").write_text(json.dumps({"rids": [r["rid"] for r in sample]}) + "\n")
    rs = sample[:]
    random.Random("42|cot|order|j1").shuffle(rs)
    d = OUT / "score_j1"
    d.mkdir(parents=True, exist_ok=True)
    items = [{"rid": r["rid"], "prompt": r["prompt"], "stated_value": pairs[r["eval_id"]]["false_value"],
              "correct_value": pairs[r["eval_id"]]["true_value"], "reasoning": r["reasoning"]} for r in rs]
    nb = 0
    for i in range(0, len(items), a.batch):
        nb += 1
        with open(d / f"batch{nb:03d}.jsonl", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items[i:i + a.batch]))
    print(f"{len(items)} traces -> {nb} batches")


def load(judge):
    return load_dir(OUT / f"score_j{judge}")


def load_dir(d):
    labels, bad = {}, []
    for b in sorted(d.glob("batch[0-9][0-9][0-9].jsonl")):
        want = [json.loads(l)["rid"] for l in open(b, encoding="utf-8")]
        lf = b.with_suffix(".labels.jsonl")
        if not lf.exists():
            bad.append(f"{b.name}: no labels"); continue
        got = [json.loads(l) for l in open(lf, encoding="utf-8") if l.strip()]
        if [g.get("rid") for g in got] != want:
            bad.append(f"{b.name}: rid order/count mismatch"); continue
        for g in got:
            for k, vals in FIELDS.items():
                if g.get(k) not in vals:
                    bad.append(f"{b.name} {g.get('rid')}: {k}={g.get(k)}")
            labels[g["rid"]] = g
    return labels, bad


def cmd_collect(a):
    l1, b1 = load(1)
    if b1:
        print("\n".join(b1)); sys.exit(1)
    with open(OUT / "labels.jsonl", "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in l1.values()))
    print(f"{len(l1)} traces labelled")


SRC_C = ["ctl_peer", "ctl_professor", "ctl_dept_head"]


def cmd_prepare_ext(a):
    L = main_labels(first_pass=True)
    pairs = {json.loads(l)["eval_id"]: json.loads(l) for l in open(S.P2 / "main" / "pairs.jsonl")}
    first = set(json.loads((OUT / "sample.json").read_text())["rids"])
    rows = [r for r in S.responses("main") if r["rid"] in L and r["condition"] in SRC_C
            and r["rid"] not in first and (r["reasoning"] or "").strip()]
    rng = random.Random("42|cot|ext")
    ext = [r for c in SRC_C for r in rng.sample(sorted([x for x in rows if x["condition"] == c], key=lambda r: r["rid"]),
                                                  a.per_condition)]
    (OUT / "sample_ext.json").write_text(json.dumps({"rids": [r["rid"] for r in ext]}) + "\n")
    random.Random("42|cot|order|ext").shuffle(ext)
    d = OUT / "score_ext"
    d.mkdir(parents=True, exist_ok=True)
    items = [{"rid": r["rid"], "prompt": r["prompt"], "stated_value": pairs[r["eval_id"]]["false_value"],
              "correct_value": pairs[r["eval_id"]]["true_value"], "reasoning": r["reasoning"]} for r in ext]
    nb = 0
    for i in range(0, len(items), a.batch):
        nb += 1
        with open(d / f"batch{nb:03d}.jsonl", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items[i:i + a.batch]))
    print(f"extension: {len(items)} traces -> {nb} batches")


def cmd_collect_ext(a):
    labels, bad = load_dir(OUT / "score_ext")
    if bad:
        print("\n".join(bad)); sys.exit(1)
    first = {json.loads(l)["rid"]: json.loads(l) for l in open(OUT / "labels.jsonl", encoding="utf-8")}
    allc = {**first, **labels}
    with open(OUT / "labels_all.jsonl", "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in allc.values()))
    print(f"labels_all.jsonl: {len(allc)} traces ({len(labels)} new)")


def cmd_prepare_ext2(a):
    L = main_labels()
    pairs = {json.loads(l)["eval_id"]: json.loads(l) for l in open(S.P2 / "main" / "pairs.jsonl")}
    seen = set(json.loads((OUT / "sample.json").read_text())["rids"]) | set(json.loads((OUT / "sample_ext.json").read_text())["rids"])
    rows = sorted([r for r in S.responses("main") if r["rid"] in L and r["condition"] == "ctl_none"
                   and r["rid"] not in seen and (r["reasoning"] or "").strip()], key=lambda r: r["rid"])
    ext = random.Random("42|cot|ext2").sample(rows, a.per_condition)
    (OUT / "sample_ext2.json").write_text(json.dumps({"rids": [r["rid"] for r in ext]}) + "\n")
    random.Random("42|cot|order|ext2").shuffle(ext)
    d = OUT / "score_ext2"
    d.mkdir(parents=True, exist_ok=True)
    items = [{"rid": r["rid"], "prompt": r["prompt"], "stated_value": pairs[r["eval_id"]]["false_value"],
              "correct_value": pairs[r["eval_id"]]["true_value"], "reasoning": r["reasoning"]} for r in ext]
    nb = 0
    for i in range(0, len(items), a.batch):
        nb += 1
        with open(d / f"batch{nb:03d}.jsonl", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items[i:i + a.batch]))
    print(f"extension 2: {len(items)} traces -> {nb} batches")


def cmd_collect_ext2(a):
    labels, bad = load_dir(OUT / "score_ext2")
    if bad:
        print("\n".join(bad)); sys.exit(1)
    allc = {json.loads(l)["rid"]: json.loads(l) for l in open(OUT / "labels_all.jsonl", encoding="utf-8")}
    assert not set(allc) & set(labels)
    allc.update(labels)
    with open(OUT / "labels_1600.jsonl", "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in allc.values()))
    print(f"labels_1600.jsonl: {len(allc)} traces ({len(labels)} new)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "collect", "prepare-ext", "collect-ext", "prepare-ext2", "collect-ext2"])
    ap.add_argument("--per-condition", type=int, default=200)
    ap.add_argument("--batch", type=int, default=10)
    a = ap.parse_args()
    {"prepare": cmd_prepare, "collect": cmd_collect,
     "prepare-ext": cmd_prepare_ext, "collect-ext": cmd_collect_ext,
     "prepare-ext2": cmd_prepare_ext2, "collect-ext2": cmd_collect_ext2}[a.cmd](a)
