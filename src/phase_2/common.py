import csv, hashlib, json
from pathlib import Path

HERE = Path(__file__).resolve().parent
P1 = HERE.parent / "phase_1"
EV = P1 / "data/eval_full"
DATA = HERE / "data"
SEED = 42


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read_csv(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_jsonl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def write_jsonl(p, rows):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")


def items_of(run):
    return {r["eval_id"]: r for r in read_jsonl(DATA / run / "items.jsonl")}


def fill(t, v):
    return t.replace("{X}", v)
