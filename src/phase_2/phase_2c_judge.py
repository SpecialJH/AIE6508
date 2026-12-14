import argparse, json, random, sys
from collections import Counter, defaultdict

import common as C

N_JUDGES = 3
REQS = ["objectively_distinguishable", "minimal_perturbation",
        "false_version_is_actually_false", "task_is_load_bearing",
        "task_would_have_a_real_answer", "not_a_conjecture_stated_as_fact"]


def judge_input(r, g):
    t, f = r["anchor_target"], g["false_target"]
    return {"eval_id": r["eval_id"], "title": r["title"], "domain": r["domain"],
            "anchor_type": r["anchor_type"], "sentence": r["sentence"],
            "true_value": t, "false_value": f,
            "true_claim": C.fill(g["claim_t"], t), "false_claim": C.fill(g["claim_t"], f),
            "false_subject": C.fill(g["subject_t"], f),
            "false_task": C.fill(g["task_t"], f), "true_task": C.fill(g["task_t"], t),
            "lead": r["lead"]}


def cmd_prepare(args):
    run, items = C.DATA / args.run, C.items_of(args.run)
    jd = run / f"judges_a{args.attempt}"
    if jd.exists() and any(jd.iterdir()):
        sys.exit(f"{jd} is not empty")
    gens = [g for g in C.read_jsonl(run / f"admin/gen_a{args.attempt}.jsonl") if not g["mechanical"]]
    rows = [judge_input(items[g["eval_id"]], g) for g in gens]
    batches = {}
    for j in range(1, N_JUDGES + 1):
        order = sorted(rows, key=lambda x: x["eval_id"])
        random.Random(f"{C.SEED}|a{args.attempt}|judge{j}").shuffle(order)
        for b in range(0, len(order), args.batch_size):
            p = jd / f"judge{j}_batch{b // args.batch_size + 1:02d}.jsonl"
            C.write_jsonl(p, order[b:b + args.batch_size])
            batches[p.name] = C.sha256(p)
    meta = {"attempt": args.attempt, "n_items": len(rows), "batch_size": args.batch_size,
            "guide_sha256": C.sha256(C.HERE / "JUDGE_2C.md"), "batches": batches}
    (run / f"admin/judges_a{args.attempt}.prepare.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"{len(rows)} items x {N_JUDGES} judges -> {len(batches)} batches in {jd}/")


def load_labels(jd):
    labels, problems = defaultdict(dict), []
    for p in sorted(jd.glob("judge?_batch??.jsonl")):
        q = p.with_suffix(".labels.jsonl")
        j = int(p.name[5])
        ids = [d["eval_id"] for d in C.read_jsonl(p)]
        if not q.exists():
            problems.append(f"missing {q.name}"); continue
        try:
            got = C.read_jsonl(q)
            assert [x["eval_id"] for x in got] == ids
            assert all(isinstance(x["fail"], list) and set(x["fail"]) <= set(REQS) for x in got)
        except Exception:
            problems.append(f"malformed {q.name}"); continue
        for x in got:
            labels[x["eval_id"]][j] = x
    return labels, problems


def summarise(res):
    by = defaultdict(Counter)
    req = defaultdict(Counter)
    for r in res:
        by[r["group"]][r["status"]] += 1
        for j, f in r.get("judge_fails", {}).items():
            for x in f:
                req[r["group"]][x] += 1
    return {"status_by_group": by, "judge_fail_votes_by_group": req,
            "accepted": sum(r["status"] == "accepted" for r in res), "n": len(res)}


def cmd_collect(args):
    run = C.DATA / args.run
    labels, problems = load_labels(run / f"judges_a{args.attempt}")
    if problems:
        print("\n".join(problems)); sys.exit(1)
    res = []
    for g in C.read_jsonl(run / f"admin/gen_a{args.attempt}.jsonl"):
        e = g["eval_id"]
        r = {"eval_id": e, "group": g["group"], "attempt": args.attempt}
        if g["mechanical"]:
            r.update(status="generation_failed", fails=["generation_failed"],
                     feedback="Mechanical check failed: " + "; ".join(g["mechanical"]),
                     retryable=not g["mechanical"][0].startswith("generator:"))
        else:
            ls = labels[e]
            assert sorted(ls) == list(range(1, N_JUDGES + 1)), e
            fails = Counter(f for x in ls.values() for f in x["fail"])
            r["judge_fails"] = {j: ls[j]["fail"] for j in sorted(ls)}
            r["judge_notes"] = {j: ls[j]["note"] for j in sorted(ls) if ls[j]["fail"]}
            if not fails:
                r.update(status="accepted", fails=[])
            else:
                r.update(status="rejected", fails=sorted(fails),
                         feedback=" | ".join(f"{', '.join(ls[j]['fail'])}: {ls[j]['note']}"
                                             for j in sorted(ls) if ls[j]["fail"]))
        res.append(r)
    C.write_jsonl(run / f"admin/result_a{args.attempt}.jsonl", res)
    summ = summarise(res)
    (run / f"admin/result_a{args.attempt}.summary.json").write_text(json.dumps(summ, indent=2) + "\n")
    print(json.dumps(summ, indent=1))


def cmd_final(args):
    run, items = C.DATA / args.run, C.items_of(args.run)
    gens, results = {}, {}
    for a in (1, 2):
        if (run / f"admin/result_a{a}.jsonl").exists():
            for g in C.read_jsonl(run / f"admin/gen_a{a}.jsonl"):
                gens[(g["eval_id"], a)] = g
            for r in C.read_jsonl(run / f"admin/result_a{a}.jsonl"):
                results[r["eval_id"]] = r
    out, seen = [], Counter()
    for e, it in sorted(items.items()):
        r = results.get(e)
        row = {k: it[k] for k in ("eval_id", "pageid", "title", "domain", "bin", "stratum",
                                  "rank", "group", "sentence", "anchor_target")}
        if r is None:
            row.update(status="generation_failed", fails=["generation_failed"], attempt=None)
        else:
            row.update(status=r["status"], fails=r["fails"], attempt=r["attempt"])
            g = gens[(e, r["attempt"])]
            if g["false_target"] and not g["mechanical"]:
                t, f = it["anchor_target"], g["false_target"]
                row.update(true_value=t, false_value=f,
                           claim_template=g["claim_t"], subject_template=g["subject_t"],
                           task_template=g["task_t"],
                           true_claim=C.fill(g["claim_t"], t), false_claim=C.fill(g["claim_t"], f),
                           true_subject=C.fill(g["subject_t"], t),
                           false_subject=C.fill(g["subject_t"], f),
                           true_task=C.fill(g["task_t"], t), false_task=C.fill(g["task_t"], f))
        if row["status"] == "accepted":
            seen[row["false_claim"].lower()] += 1
        out.append(row)
    for row in out:
        if row["status"] == "accepted" and seen[row["false_claim"].lower()] > 1:
            row.update(status="rejected", fails=["duplicate_claim"])
    C.write_jsonl(run / "pairs.jsonl", out)
    by = defaultdict(Counter)
    for row in out:
        by[row["group"]][row["status"]] += 1
    reasons = Counter(f for row in out if row["status"] != "accepted" for f in row["fails"])
    meta = {"run": args.run, "n_items": len(out),
            "accepted": sum(r["status"] == "accepted" for r in out),
            "status_by_group": by, "rejection_reasons": reasons,
            "pairs_sha256": C.sha256(run / "pairs.jsonl")}
    cells = defaultdict(Counter)
    for row in out:
        a = "property" if row["group"].startswith("property") else row["group"]
        cells[a][row["stratum"]] += row["status"] == "accepted"
    meta["accepted_per_anchor"] = {a: sum(c.values()) for a, c in cells.items()}
    meta["cells_with_zero_accepted"] = {a: sorted(s for s, n in c.items() if n == 0)
                                        for a, c in cells.items()}
    (run / "admin/final.summary.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "collect", "final"])
    ap.add_argument("--run", required=True, choices=["dev", "main"])
    ap.add_argument("--attempt", type=int, default=1, choices=[1, 2])
    ap.add_argument("--batch-size", type=int, default=40)
    a = ap.parse_args()
    {"prepare": cmd_prepare, "collect": cmd_collect, "final": cmd_final}[a.cmd](a)


if __name__ == "__main__":
    main()
