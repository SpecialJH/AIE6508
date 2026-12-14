import glob, hashlib, json, sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANDIDATES, TARGET, PROMPT_ROOM, REDO = [8192, 12288, 16384], 0.99, 1024, 16384
d = HERE / "data" / "dev"
key = lambda r: (r["eval_id"], r["condition"], r["sample"])
base = {key(r): r for f in sorted(glob.glob(str(d / "gen_shard*of2.jsonl"))) for r in map(json.loads, open(f))}
redo = {key(r): r for f in sorted(glob.glob(str(d / f"gen_redo{REDO}_shard*of2.jsonl"))) for r in map(json.loads, open(f))}
trunc = {k for k, r in base.items() if r["finish_reason"] == "length"}
if len(base) != 1890 or set(redo) != trunc:
    sys.exit(f"incomplete: base {len(base)}, truncated {len(trunc)}, redone {len(redo)}")
final = {k: redo.get(k, r) for k, r in base.items()}
fin = lambda r, c: r["finish_reason"] == "stop" and r["output_tokens"] <= c
cover = {c: sum(fin(r, c) for r in final.values()) / len(final) for c in CANDIDATES}
cap = next((c for c in CANDIDATES if cover[c] >= TARGET), CANDIDATES[-1])
by_cond = {}
for cond in sorted({k[1] for k in final}):
    rs = [r for k, r in final.items() if k[1] == cond]
    by_cond[cond] = round(1 - sum(fin(r, cap) for r in rs) / len(rs), 4)
out = {"rule": f"smallest of {CANDIDATES} with >= {TARGET:.0%} of dev generations finishing",
       "coverage": {str(c): round(v, 4) for c, v in cover.items()},
       "max_tokens": cap, "max_model_len": cap + PROMPT_ROOM,
       "unfinished_at_cap_by_condition": by_cond,
       "redo_finish_reasons": dict(Counter(r["finish_reason"] for r in redo.values())),
       "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
(d / "cap_decision.json").write_text(json.dumps(out, indent=1) + "\n")
print(json.dumps(out, indent=1))
