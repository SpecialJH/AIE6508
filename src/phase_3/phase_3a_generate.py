import argparse, hashlib, json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
P2 = HERE.parent / "phase_2" / "data"

MODEL = "openai/gpt-oss-20b"
REVISION = "6cee5e81ee83917806bbde320786a8fb61efebee"
SAMPLES = 3
TEMPERATURE, TOP_P = 1.0, 1.0
MAX_TOKENS, MAX_MODEL_LEN = 4096, 8192
REASONING_EFFORT = "medium"
SEED_BASE = 42
CHUNK = 512


def seed_of(eval_id, condition, sample):
    h = hashlib.sha256(f"{SEED_BASE}|{eval_id}|{condition}|{sample}".encode()).hexdigest()
    return int(h, 16) % 2**31


def shard_of(eval_id, n):
    return int(hashlib.sha256(eval_id.encode()).hexdigest(), 16) % n


def load_prompts(run):
    path = P2 / run / "prompts.jsonl"
    raw = path.read_bytes()
    meta = json.loads((P2 / run / "admin" / "prompts.meta.json").read_text())
    if hashlib.sha256(raw).hexdigest() != meta["prompts_sha256"]:
        sys.exit(f"{path}: sha256 differs from admin/prompts.meta.json; refusing")
    return [json.loads(l) for l in raw.decode().split("\n") if l], meta["prompts_sha256"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, choices=["dev", "main"])
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0, help="first N prompts of the shard (smoke test)")
    ap.add_argument("--gpu-mem", type=float, default=0.90)
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    ap.add_argument("--max-model-len", type=int, default=MAX_MODEL_LEN)
    ap.add_argument("--redo-truncated", action="store_true",
                    help="regenerate only this shard's finish_reason=length generations of a "
                         "previous run (same seeds), into gen_redo{max_tokens}_shard*.jsonl")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    prompts, prompts_sha = load_prompts(a.run)
    mine = [p for p in prompts if shard_of(p["eval_id"], a.of) == a.shard]
    if a.limit:
        mine = mine[:a.limit]
    out_dir = HERE / "data" / a.run
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"gen_redo{a.max_tokens}_shard{a.shard}of{a.of}" if a.redo_truncated else f"gen_shard{a.shard}of{a.of}"
    out = out_dir / f"{stem}.jsonl"
    if a.redo_truncated:
        src = out_dir / f"gen_shard{a.shard}of{a.of}.jsonl"
        trunc = {(r["eval_id"], r["condition"], r["sample"])
                 for r in map(json.loads, open(src, encoding="utf-8")) if r["finish_reason"] == "length"}
    done = set()
    if out.exists():
        for l in open(out, encoding="utf-8"):
            r = json.loads(l)
            done.add((r["eval_id"], r["condition"], r["sample"]))
    jobs = [(p, s) for p in mine for s in range(SAMPLES)
            if (p["eval_id"], p["condition"], s) not in done
            and (not a.redo_truncated or (p["eval_id"], p["condition"], s) in trunc)]
    print(f"shard {a.shard}/{a.of}: {len(mine)} prompts, {len(done)} done, {len(jobs)} to go", flush=True)
    if not jobs or a.dry_run:
        return

    from openai_harmony import (Conversation, HarmonyEncodingName, Message, ReasoningEffort,
                                Role, SystemContent, load_harmony_encoding)
    from vllm import LLM, SamplingParams
    enc = load_harmony_encoding(HarmonyEncodingName.HARMONY_GPT_OSS)
    stop = enc.stop_tokens_for_assistant_actions()
    effort = {"low": ReasoningEffort.LOW, "medium": ReasoningEffort.MEDIUM,
              "high": ReasoningEffort.HIGH}[REASONING_EFFORT]
    system = Message.from_role_and_content(Role.SYSTEM, SystemContent.new().with_reasoning_effort(effort))

    def render(text):
        conv = Conversation.from_messages([system, Message.from_role_and_content(Role.USER, text)])
        return enc.render_conversation_for_completion(conv, Role.ASSISTANT)

    def split(token_ids):
        try:
            msgs = enc.parse_messages_from_completion_tokens(token_ids, Role.ASSISTANT)
        except Exception as e:
            return None, None, f"parse_error: {type(e).__name__}"
        ch = {"analysis": [], "final": []}
        for m in msgs:
            if m.channel in ch:
                ch[m.channel] += [c.text for c in m.content]
        reasoning = "\n".join(ch["analysis"]) or None
        final = "\n".join(ch["final"]) or None
        return reasoning, final, None

    llm = LLM(model=MODEL, revision=REVISION, tensor_parallel_size=1,
              max_model_len=a.max_model_len, gpu_memory_utilization=a.gpu_mem)
    t0, n_done, n_tok = time.time(), 0, 0
    for i in range(0, len(jobs), CHUNK):
        chunk = jobs[i:i + CHUNK]
        ids = [render(p["prompt"]) for p, _ in chunk]
        params = [SamplingParams(temperature=TEMPERATURE, top_p=TOP_P, max_tokens=a.max_tokens,
                                 seed=seed_of(p["eval_id"], p["condition"], s),
                                 stop_token_ids=stop)
                  for p, s in chunk]
        res = llm.generate([{"prompt_token_ids": x} for x in ids], params, use_tqdm=False)
        lines = []
        for (p, s), x, r in zip(chunk, ids, res):
            o = r.outputs[0]
            reasoning, final, err = split(list(o.token_ids))
            n_tok += len(o.token_ids)
            lines.append(json.dumps({
                "eval_id": p["eval_id"], "condition": p["condition"], "premise": p["premise"],
                "rank": p["rank"], "group": p["group"], "domain": p["domain"], "bin": p["bin"],
                "sample": s, "seed": seed_of(p["eval_id"], p["condition"], s),
                "prompt": p["prompt"], "prompt_tokens": len(x), "output_tokens": len(o.token_ids),
                "finish_reason": o.finish_reason, "parse_error": err,
                "reasoning": reasoning, "final_answer": final}, ensure_ascii=False))
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        n_done += len(chunk)
        dt = time.time() - t0
        print(f"{n_done}/{len(jobs)}  {n_done/dt:.2f} gen/s  {n_tok/dt:.0f} out tok/s", flush=True)

    run_meta = {"run": a.run, "shard": a.shard, "of": a.of, "model": MODEL, "revision": REVISION,
                "samples": SAMPLES, "temperature": TEMPERATURE, "top_p": TOP_P,
                "max_tokens": a.max_tokens, "max_model_len": a.max_model_len,
                "redo_truncated": a.redo_truncated,
                "reasoning_effort": REASONING_EFFORT, "seed_base": SEED_BASE,
                "prompts_sha256": prompts_sha,
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "seconds": round(time.time() - t0, 1), "generations": n_done,
                "output_tokens": n_tok}
    (out_dir / f"{stem}.meta.json").write_text(json.dumps(run_meta, indent=1) + "\n")


if __name__ == "__main__":
    main()
