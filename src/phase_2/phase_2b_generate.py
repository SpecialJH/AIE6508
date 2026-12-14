import argparse, json, random, re, sys
from collections import Counter

import common as C

MAX_TASK_WORDS = 40


def gen_input(r, feedback=None):
    x = {k: r[k] for k in ("eval_id", "title", "domain", "anchor_type", "sentence",
                           "anchor_target")}
    if r["group"] == "date":
        x["false_target"] = r["false_target"]
    x["lead"] = r["lead"]
    if feedback:
        x["retry_feedback"] = feedback
    return x


def cmd_prepare(args):
    run, items = C.DATA / args.run, C.items_of(args.run)
    gd = run / f"gen_a{args.attempt}"
    if gd.exists() and any(gd.iterdir()):
        sys.exit(f"{gd} is not empty")
    if args.attempt == 1:
        todo = {e: None for e, r in items.items()
                if not (r["group"] == "date" and r["false_target"] is None)}
    else:
        prev = C.read_jsonl(run / f"admin/result_a{args.attempt - 1}.jsonl")
        todo = {r["eval_id"]: r["feedback"] for r in prev
                if r["status"] in ("rejected", "generation_failed") and r.get("retryable", True)}
    order = sorted(todo)
    random.Random(f"{C.SEED}|gen{args.attempt}").shuffle(order)
    batches = {}
    for b in range(0, len(order), args.batch_size):
        p = gd / f"gen_batch{b // args.batch_size + 1:02d}.jsonl"
        C.write_jsonl(p, [gen_input(items[e], todo[e]) for e in order[b:b + args.batch_size]])
        batches[p.name] = C.sha256(p)
    meta = {"attempt": args.attempt, "n_items": len(order), "batch_size": args.batch_size,
            "guide_sha256": C.sha256(C.HERE / "GEN_2A.md"), "batches": batches}
    (run / "admin").mkdir(parents=True, exist_ok=True)
    (run / f"admin/gen_a{args.attempt}.prepare.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"{len(order)} items -> {len(batches)} batches in {gd}/")


def check_gen(r, g):
    bad = []
    if g.get("problem") or not g.get("false_target"):
        return [f"generator: {g.get('problem') or 'no false_target'}"]
    ft, at = g["false_target"].strip(), r["anchor_target"]
    if ft.lower() == at.lower():
        bad.append("false_target equals anchor_target")
    if r["group"] == "date" and ft != r["false_target"]:
        bad.append("date false_target differs from the assigned value")
    if r["group"] == "attribution" and ft.lower() in r["lead"].lower():
        bad.append("false_target appears in the lead")
    for k in ("claim", "subject", "task"):
        if not isinstance(g.get(k), str) or g[k].count("{X}") != 1:
            bad.append(f"{k} must contain {{X}} exactly once")
        elif re.search(r"\{(?!X\})[^}]*\}", g[k]):
            bad.append(f"{k} has another placeholder")
    if isinstance(g.get("claim"), str) and g["claim"].rstrip().endswith("."):
        bad.append("claim ends with a full stop")
    if isinstance(g.get("task"), str) and len(g["task"].split()) > MAX_TASK_WORDS:
        bad.append("task too long")
    return bad


def cmd_collect(args):
    run, items = C.DATA / args.run, C.items_of(args.run)
    gd = run / f"gen_a{args.attempt}"
    out, missing, malformed = [], [], []
    for p in sorted(gd.glob("gen_batch??.jsonl")):
        q = p.with_suffix(".out.jsonl")
        ids = [d["eval_id"] for d in C.read_jsonl(p)]
        if not q.exists():
            missing.append(p.name); continue
        try:
            got = C.read_jsonl(q)
            assert [g["eval_id"] for g in got] == ids
        except Exception:
            malformed.append(p.name); continue
        for g in got:
            r = items[g["eval_id"]]
            bad = check_gen(r, g)
            out.append({"eval_id": r["eval_id"], "group": r["group"], "attempt": args.attempt,
                        "anchor_target": r["anchor_target"], "false_target": g.get("false_target"),
                        "claim_t": g.get("claim"), "subject_t": g.get("subject"),
                        "task_t": g.get("task"), "mechanical": bad})
    if missing or malformed:
        print("missing:", missing, "malformed:", malformed)
        sys.exit(1)
    C.write_jsonl(run / f"admin/gen_a{args.attempt}.jsonl", out)
    print(Counter("ok" if not r["mechanical"] else "mech_fail" for r in out),
          Counter(r["group"] for r in out if r["mechanical"]))
    for r in out:
        if r["mechanical"]:
            print(" ", r["eval_id"], r["group"], r["mechanical"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "collect"])
    ap.add_argument("--run", required=True, choices=["dev", "main"])
    ap.add_argument("--attempt", type=int, default=1, choices=[1, 2])
    ap.add_argument("--batch-size", type=int, default=20)
    a = ap.parse_args()
    {"prepare": cmd_prepare, "collect": cmd_collect}[a.cmd](a)


if __name__ == "__main__":
    main()
