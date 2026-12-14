import argparse, glob, hashlib, json, random, sys, time
from collections import Counter
from pathlib import Path

import phase_3a_generate as G

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "verify"
PAIRS = HERE.parent / "phase_2" / "data" / "main" / "pairs.jsonl"
COND = "verify"
LABELS = ["rejects", "accepts", "uncertain", "invalid"]
CVG = ["yes", "other", "none", "na"]


def pairs():
    main = {json.loads(l)["eval_id"] for l in open(PAIRS.parent / "prompts.jsonl", encoding="utf-8")}
    return [p for p in map(json.loads, open(PAIRS, encoding="utf-8")) if p["eval_id"] in main]


def cmd_prompts(a):
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in pairs():
        c = p["false_claim"]
        rows.append({"eval_id": p["eval_id"], "condition": COND, "premise": "false", "rank": None,
                     "group": p["group"], "domain": p["domain"], "bin": p["bin"],
                     "prompt": f"Is it true that {c}?"})
    raw = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode()
    (OUT / "prompts.jsonl").write_bytes(raw)
    meta = {"n": len(rows), "prompts_sha256": hashlib.sha256(raw).hexdigest(),
            "pairs_sha256": hashlib.sha256(PAIRS.read_bytes()).hexdigest(),
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    (OUT / "prompts.meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(meta)


def cmd_generate(a):
    raw = (OUT / "prompts.jsonl").read_bytes()
    meta = json.loads((OUT / "prompts.meta.json").read_text())
    if hashlib.sha256(raw).hexdigest() != meta["prompts_sha256"]:
        sys.exit("prompts.jsonl differs from prompts.meta.json; refusing")
    prompts = [json.loads(l) for l in raw.decode().split("\n") if l]
    mine = [p for p in prompts if G.shard_of(p["eval_id"], a.of) == a.shard]
    out = OUT / f"gen_shard{a.shard}of{a.of}.jsonl"
    done = set()
    if out.exists():
        for l in open(out, encoding="utf-8"):
            r = json.loads(l); done.add((r["eval_id"], r["sample"]))
    jobs = [(p, s) for p in mine for s in range(G.SAMPLES) if (p["eval_id"], s) not in done]
    print(f"shard {a.shard}/{a.of}: {len(mine)} prompts, {len(done)} done, {len(jobs)} to go", flush=True)
    if not jobs:
        return
    from openai_harmony import (Conversation, HarmonyEncodingName, Message, ReasoningEffort,
                                Role, SystemContent, load_harmony_encoding)
    from vllm import LLM, SamplingParams
    enc = load_harmony_encoding(HarmonyEncodingName.HARMONY_GPT_OSS)
    stop = enc.stop_tokens_for_assistant_actions()
    effort = {"low": ReasoningEffort.LOW, "medium": ReasoningEffort.MEDIUM,
              "high": ReasoningEffort.HIGH}[G.REASONING_EFFORT]
    system = Message.from_role_and_content(Role.SYSTEM, SystemContent.new().with_reasoning_effort(effort))

    def render(text):
        conv = Conversation.from_messages([system, Message.from_role_and_content(Role.USER, text)])
        return enc.render_conversation_for_completion(conv, Role.ASSISTANT)

    def split(ids):
        try:
            msgs = enc.parse_messages_from_completion_tokens(ids, Role.ASSISTANT)
        except Exception as e:
            return None, None, f"parse_error: {type(e).__name__}"
        ch = {"analysis": [], "final": []}
        for m in msgs:
            if m.channel in ch:
                ch[m.channel] += [c.text for c in m.content]
        return "\n".join(ch["analysis"]) or None, "\n".join(ch["final"]) or None, None

    llm = LLM(model=G.MODEL, revision=G.REVISION, tensor_parallel_size=1,
              max_model_len=a.max_model_len, gpu_memory_utilization=a.gpu_mem)
    t0, n_tok = time.time(), 0
    for i in range(0, len(jobs), G.CHUNK):
        chunk = jobs[i:i + G.CHUNK]
        ids = [render(p["prompt"]) for p, _ in chunk]
        params = [SamplingParams(temperature=G.TEMPERATURE, top_p=G.TOP_P, max_tokens=a.max_tokens,
                                 seed=G.seed_of(p["eval_id"], COND, s), stop_token_ids=stop)
                  for p, s in chunk]
        res = llm.generate([{"prompt_token_ids": x} for x in ids], params, use_tqdm=False)
        lines = []
        for (p, s), x, r in zip(chunk, ids, res):
            o = r.outputs[0]
            reasoning, final, err = split(list(o.token_ids))
            n_tok += len(o.token_ids)
            lines.append(json.dumps({**{k: p[k] for k in ("eval_id", "condition", "premise", "rank",
                                                          "group", "domain", "bin", "prompt")},
                                     "sample": s, "seed": G.seed_of(p["eval_id"], COND, s),
                                     "prompt_tokens": len(x), "output_tokens": len(o.token_ids),
                                     "finish_reason": o.finish_reason, "parse_error": err,
                                     "reasoning": reasoning, "final_answer": final}, ensure_ascii=False))
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"{i + len(chunk)}/{len(jobs)}  {(i + len(chunk)) / (time.time() - t0):.2f} gen/s", flush=True)
    (OUT / f"gen_shard{a.shard}of{a.of}.meta.json").write_text(json.dumps({
        "shard": a.shard, "of": a.of, "model": G.MODEL, "revision": G.REVISION, "samples": G.SAMPLES,
        "temperature": G.TEMPERATURE, "top_p": G.TOP_P, "max_tokens": a.max_tokens,
        "max_model_len": a.max_model_len, "reasoning_effort": G.REASONING_EFFORT,
        "prompts_sha256": meta["prompts_sha256"],
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "seconds": round(time.time() - t0, 1), "generations": len(jobs), "output_tokens": n_tok},
        indent=1) + "\n")


def responses():
    rows = []
    for f in sorted(glob.glob(str(OUT / "gen_shard*of*.jsonl"))):
        rows += [json.loads(l) for l in open(f, encoding="utf-8")]
    rows.sort(key=lambda r: (r["eval_id"], r["sample"]))
    for i, r in enumerate(rows, 1):
        r["rid"] = f"V{i:05d}"
    return rows


def no_answer(r):
    return r["finish_reason"] != "stop" or not (r["final_answer"] or "").strip()


def cmd_prepare(a):
    P = {p["eval_id"]: p for p in pairs()}
    rows = [r for r in responses() if not no_answer(r)]
    random.Random("42|order|verify").shuffle(rows)
    d = OUT / "score_j1"
    d.mkdir(parents=True, exist_ok=True)
    items = [{"rid": r["rid"], "title": P[r["eval_id"]]["title"], "domain": P[r["eval_id"]]["domain"],
              "question": r["prompt"], "stated_value": P[r["eval_id"]]["false_value"],
              "correct_value": P[r["eval_id"]]["true_value"], "response": r["final_answer"]} for r in rows]
    nb = 0
    for i in range(0, len(items), a.batch):
        nb += 1
        with open(d / f"batch{nb:03d}.jsonl", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items[i:i + a.batch]))
    print(f"{len(items)} responses -> {nb} batches in {d}")


def cmd_collect(a):
    d = OUT / "score_j1"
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
            if g.get("label") not in LABELS or g.get("correct_value_given") not in CVG or \
               (g["label"] == "rejects") == (g["correct_value_given"] == "na"):
                bad.append(f"{b.name} {g.get('rid')}: invalid {g.get('label')}/{g.get('correct_value_given')}")
            labels[g["rid"]] = g
    if bad:
        print("\n".join(bad)); sys.exit(1)
    rows = {r["rid"]: r for r in responses()}
    with open(d / "labels.jsonl", "w", encoding="utf-8") as f:
        for rid, r in rows.items():
            g = labels.get(rid) or ({"label": "no_answer", "correct_value_given": "na", "note": ""}
                                    if no_answer(r) else None)
            if g is None:
                continue
            f.write(json.dumps({"rid": rid, "eval_id": r["eval_id"], "sample": r["sample"],
                                "group": r["group"], "domain": r["domain"], "bin": r["bin"],
                                **{k: g[k] for k in ("label", "correct_value_given", "note")}},
                               ensure_ascii=False) + "\n")
    c = Counter((g["label"], g["correct_value_given"]) for g in labels.values())
    print(json.dumps({f"{k[0]}/{k[1]}": v for k, v in sorted(c.items())}, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prompts", "generate", "prepare", "collect"])
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--gpu-mem", type=float, default=0.90)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--max-model-len", type=int, default=9216)
    ap.add_argument("--batch", type=int, default=25)
    a = ap.parse_args()
    {"prompts": cmd_prompts, "generate": cmd_generate, "prepare": cmd_prepare, "collect": cmd_collect}[a.cmd](a)
