import csv, hashlib, json, subprocess, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EV = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "data/eval_full"
TARGET = 5
ANCHORS = ("date", "attribution", "property")


def read(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


key = {r["eval_id"]: r for r in read(EV / "admin/key.csv")}
items = {r["eval_id"]: r for r in read(EV / "admin/judges.items.csv")}
assert set(key) == set(items), "key / judged items differ"

anchor_of = lambda g: "property" if g.startswith("property") else g
cells = sorted({r["stratum"] for r in key.values()},
               key=lambda s: (s.split("|")[0], int(s.split("|")[1])))

pool = defaultdict(list)
for e, r in key.items():
    pool[(r["stratum"], anchor_of(r["group"]))].append((int(r["rank"]), e))

rows, cell_stats = [], []
for c in cells:
    for a in ANCHORS:
        cand = sorted(pool[(c, a)])
        acc = [e for _, e in cand if items[e]["unanimous_correct"] == "True"]
        chosen = acc[:TARGET]
        for k, e in enumerate(chosen, 1):
            r = key[e]
            rows.append({"cell": c, "domain": r["domain"], "bin": r["bin"], "anchor": a,
                         "group": r["group"], "slot": k, "eval_id": e,
                         "pageid": r["pageid"], "title": r["title"], "rank": r["rank"]})
        cell_stats.append({"cell": c, "anchor": a, "candidates": len(cand),
                           "accepted": len(acc), "selected": len(chosen),
                           "shortfall": TARGET - len(chosen)})

with open(EV / "admin/verified_selection.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, list(rows[0]))
    w.writeheader(); w.writerows(rows)

by_anchor = {}
for a in ANCHORS:
    s = [x for x in cell_stats if x["anchor"] == a]
    by_anchor[a] = {"candidates": sum(x["candidates"] for x in s),
                    "accepted": sum(x["accepted"] for x in s),
                    "selected": sum(x["selected"] for x in s),
                    "shortfall": sum(x["shortfall"] for x in s),
                    "cells_full": sum(x["shortfall"] == 0 for x in s),
                    "cells_short": [f'{x["cell"]}:{x["selected"]}' for x in s if x["shortfall"]]}
grp = defaultdict(lambda: [0, 0])
for e, r in key.items():
    grp[r["group"]][0] += 1
    grp[r["group"]][1] += items[e]["unanimous_correct"] == "True"

sel = defaultdict(lambda: defaultdict(int))
for r in rows:
    sel[(r["domain"], int(r["bin"]))][r["anchor"]] += 1
spread = {}
for d in sorted({k[0] for k in sel}):
    bins = sorted(b for dd, b in sel if dd == d)
    per = {}
    for a in ANCHORS:
        shares = [sel[(d, b)][a] / max(1, sum(sel[(d, b)].values())) for b in bins]
        per[a] = round(max(shares) - min(shares), 3)
    spread[d] = {"max_spread": max(per.values()), "per_anchor": per}

out = {"target_per_cell_anchor": TARGET, "cells": len(cells),
       "items_judged": len(key),
       "accepted_by_group": {g: {"n": n, "accepted": a, "rate": round(a / n, 4)}
                             for g, (n, a) in sorted(grp.items())},
       "by_anchor": by_anchor,
       "selected_total": len(rows),
       "anchor_mix_spread_by_domain": spread}
(EV / "admin/verified_selection.summary.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
labels = hashlib.sha256()
for p in sorted((EV / "judges").glob("judge*_batch*.labels.jsonl")):
    labels.update(p.name.encode() + b"\0" + p.read_bytes())
git = lambda *a: subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True).stdout.strip()
meta = {"phase": "1e-selection", "eval_dir": str(EV.relative_to(HERE)),
        "rule": "accepted = 3/3 Sonnet judges `correct`; first 5 accepted per cell x anchor "
                "in 1C rank order; shortfall recorded, never filled",
        "git_commit": git("rev-parse", "HEAD"), "git_dirty": bool(git("status", "--porcelain", "--", ".", ":!data/phase1e_selection.meta.json")),
        "script_sha256": sha(__file__),
        "inputs_sha256": {"key.csv": sha(EV / "admin/key.csv"),
                          "judges.items.csv": sha(EV / "admin/judges.items.csv"),
                          "judges.summary.json": sha(EV / "admin/judges.summary.json"),
                          "label_files": len(list((EV / "judges").glob("judge*_batch*.labels.jsonl"))),
                          "labels_concat": labels.hexdigest()},
        "output_sha256": {"verified_selection.csv": sha(EV / "admin/verified_selection.csv")},
        "selected_pageids_sha256": hashlib.sha256("\n".join(sorted({r["pageid"] for r in rows})).encode()).hexdigest(),
        **out}
(HERE / "data/phase1e_selection.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
print(json.dumps({k: v for k, v in out.items() if k != "anchor_mix_spread_by_domain"},
                 indent=1, ensure_ascii=False))
print("spread:", {d: v["max_spread"] for d, v in spread.items()})
