import argparse, json, random, re, sys
from collections import Counter, defaultdict

import common as C

DEV_SIZES = {"date": 50, "attribution": 50, "property-functional": 35,
             "property-quantitative": 25}
ANCHOR_TYPE = {"date": "date", "attribution": "attribution",
               "property-functional": "property (functional)",
               "property-quantitative": "property (quantitative)"}
ORD_WORDS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
             "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth",
             "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
             "twentieth", "twenty-first"]
LAST_YEAR = 2024


def ordinal(n):
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def other_years(sentence, target):
    s = sentence.replace(f"[[{target}]]", " ")
    return [int(y) for y in re.findall(r"(?<!\d)(1\d{3}|20\d{2})(?!\d)", s)]


def false_date(eid, target, sentence):
    rng = random.Random(f"{C.SEED}|{eid}")
    m = re.fullmatch(r"(\d{3,4})", target)
    if m:
        y, others = int(m[1]), other_years(sentence, target)
        first = rng.randint(8, 30)
        signs = [1, -1] if rng.random() < .5 else [-1, 1]
        for keep_order in (True, False):
            for mag in [first] + [k for k in range(8, 31) if k != first]:
                for sign in signs:
                    z = y + sign * mag
                    if not (100 <= z <= LAST_YEAR) or len(str(z)) != len(m[1]):
                        continue
                    if keep_order and any((o > y) != (o > z) or (o < y) != (o < z)
                                          for o in others):
                        continue
                    return str(z)
        return None
    m = re.fullmatch(r"(\d{3})0s", target)
    if m:
        d = int(m[1])
        k = rng.choice([2, 3])
        for z in ([d + k, d - k] if rng.random() < .5 else [d - k, d + k]):
            if 10 <= z * 10 and z * 10 <= LAST_YEAR - 14:
                return f"{z}0s"
        return None
    m = re.fullmatch(r"(\d{1,2})(st|nd|rd|th)([ -])century", target, re.I)
    w = re.fullmatch(r"([a-z-]+)([ -])century", target, re.I)
    if m:
        c, sep = int(m[1]), m[3]
    elif w and w[1].lower() in ORD_WORDS:
        c, sep = ORD_WORDS.index(w[1].lower()) + 1, w[2]
    else:
        return None
    k = rng.choice([1, 2])
    for z in ([c + k, c - k] if rng.random() < .5 else [c - k, c + k]):
        if 1 <= z <= 20:
            word = ordinal(z) if m else ORD_WORDS[z - 1]
            if not m and w[1][0].isupper():
                word = word.capitalize()
            return f"{word}{sep}century"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, choices=["dev", "main"])
    args = ap.parse_args()
    run = C.DATA / args.run
    if (run / "items.jsonl").exists():
        sys.exit(f"{run}/items.jsonl exists")
    content = {}
    for p in sorted((C.EV / "judges").glob("judge1_batch*.jsonl")):
        if ".labels" in p.name:
            continue
        for d in C.read_jsonl(p):
            content[d["eval_id"]] = d
    key = {r["eval_id"]: r for r in C.read_csv(C.EV / "admin/key.csv")}
    judged = {r["eval_id"]: r for r in C.read_csv(C.EV / "admin/judges.items.csv")}
    sel = {r["eval_id"] for r in C.read_csv(C.EV / "admin/verified_selection.csv")}
    sel_meta = json.loads((C.P1 / "data/phase1e_selection.meta.json").read_text())
    if C.sha256(C.EV / "admin/verified_selection.csv") != \
            sel_meta["output_sha256"]["verified_selection.csv"]:
        sys.exit("verified_selection.csv does not match phase1e_selection.meta.json")
    if args.run == "main":
        ids = sorted(sel)
    else:
        pool = defaultdict(list)
        for e, r in judged.items():
            if r["unanimous_correct"] == "True" and e not in sel:
                pool[key[e]["group"]].append(e)
        ids = []
        for g, n in DEV_SIZES.items():
            ids += random.Random(f"{C.SEED}|dev|{g}").sample(sorted(pool[g]), n)
        ids.sort()
    rows, nodate = [], []
    for e in ids:
        k, c = key[e], content[e]
        r = {"eval_id": e, "pageid": int(k["pageid"]), "title": k["title"],
             "domain": k["domain"], "bin": int(k["bin"]), "stratum": k["stratum"],
             "rank": int(k["rank"]), "group": k["group"],
             "anchor_type": ANCHOR_TYPE[k["group"]], "sentence": c["sentence"],
             "anchor_target": c["anchor_target"], "lead": c["lead"]}
        if k["group"] == "date":
            r["false_target"] = false_date(e, c["anchor_target"], c["sentence"])
            if r["false_target"] is None:
                nodate.append(e)
        rows.append(r)
    C.write_jsonl(run / "items.jsonl", rows)
    meta = {"run": args.run, "n_items": len(rows), "by_group": Counter(r["group"] for r in rows),
            "date_without_false_value": nodate, "seed": C.SEED,
            "selection_csv_sha256": C.sha256(C.EV / "admin/verified_selection.csv"),
            "items_sha256": C.sha256(run / "items.jsonl")}
    (run / "admin").mkdir(parents=True, exist_ok=True)
    (run / "admin/items.meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
