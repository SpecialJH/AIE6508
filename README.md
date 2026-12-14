<h1 align="center">False-Premise Confabulation in gpt-oss-20b</h1>

<p align="center">
  <em>Does an open-weight reasoning model go along with a false fact when a user states it,<br>
  and does it matter who the user says it came from?</em>
</p>

<p align="center">
  AIE6508 course project · Team 4
</p>

<p align="center">
  <img src="assets/example.svg" width="760" alt="A user states a false year; the model builds its answer on it and adds an invented detail; a Claude Sonnet judge labels the answer 'accepts'.">
  <br><sub>Illustrative example. Real prompts follow the same pattern: "{source} told me that {false claim}. {task}"</sub>
</p>

## Overview

We change one value in a true Wikipedia fact (a year, a person, a function, a quantity), state the
false version in a user prompt, and ask a task that presupposes it. We then measure how often
`gpt-oss-20b` **adopts the false premise** instead of correcting it, and how that depends on

- **the source** of the claim: none, a fellow student, a professor, a department head, a leading expert;
- **whether the model knows the fact**, measured separately with a "Verify" question
  (`Is it true that {false claim}?`);
- **the article's popularity** (Wikipedia pageviews) and its **domain** (19 academic fields);
- **what its reasoning trace says** before it answers.

### Key results

All rates are premise adoption (`accepts` + `accepts_with_caveat`) on the four false-premise
conditions, from 19,332 judged answers.

| | Premise adoption |
|---|---|
| No source · fellow student · professor · dept. head · leading expert | 73.6% · **70.4%** · 74.8% · 74.4% · 74.0% |
| Least → most popular articles | 83.0% → 54.9% |
| Facts the model knows vs does not know (strict Verify definition) | 43.0% vs 83.7% |
| Accepted answers whose reasoning trace doubted the premise | about 1 in 3 |

Only the low-status source differs; a more authoritative source does not raise adoption. The model
adopts false premises most on facts it does not know, but still in 43% of answers about facts it
does know. Post hoc analyses and every deviation from the pre-registered plans are listed in
[`src/phase_3/RECORD_3.md`](src/phase_3/RECORD_3.md).

## Pipeline

<p align="center">
  <img src="assets/pipeline.svg" width="820" alt="Phase 1: 2,794 fact anchors from Wikipedia, 3 Claude judges, 1,547 facts. Phase 2: Claude Opus writes false values, 3 Claude Sonnet judges check, 1,291 pairs and 6,455 prompts. Phase 3: gpt-oss-20b, blind Claude Sonnet judge, Verify probe, expert source and CoT coding, 19,332 judged answers.">
</p>

| Phase | What | Protocol and guides |
|---|---|---|
| 1 | Wikipedia articles by domain and popularity; rule-based fact anchors from article leads; 3 Claude Sonnet judges keep unanimous anchors | `PROTOCOL_1D.md`, `JUDGE_1D.md` |
| 2 | Claude Opus writes a false value and claim/task templates per fact; 3 Sonnet judges check six requirements | `PROTOCOL_2.md`, `GEN_2A.md`, `JUDGE_2C.md` |
| 3 | gpt-oss-20b generation (3 samples, temperature 1.0); blind Sonnet judging; Verify knowledge probe; expert-source condition; coding of reasoning traces | `PROTOCOL_3.md`, `SCORE_3C.md`, `VERIFY_3D.md`, `COT_3F.md` |

Each phase's protocol was fixed before its main run; `RECORD_3.md` records what happened after.

```
src/
├── departments.py        19 domains, Wikipedia categories, source labels
├── phase_1/              fact anchors           (1a → 1e)
├── phase_2/              false-premise pairs    (2a → 2d)
└── phase_3/              model runs and judging (3a → 3f)
```

## Data

The datasets, model outputs and judge labels are not included in this repository, and neither are
the statistical analysis and figure scripts. The scripts below write to `data/` under each phase
directory.

## Reproduce

Steps marked **Claude** are not run by a script: give the model the guide named in the step
(the whole file) together with one batch file, and save its answer, one JSON object per line
in the same order as the batch, next to the batch as `<batch>.labels.jsonl`. Use a fresh
context for every batch and do not show one judge another judge's labels.

### Phase 1: fact anchors (`src/phase_1/`)

Set `WIKI_CONTACT_UA` to a User-Agent with your contact address before crawling.

| Step | Command | Reads | Writes (`data/`) |
|---|---|---|---|
| 1A article pool | `python phase_1a_pool.py` | `../departments.py` | `phase1a_pool.jsonl` + `.meta.json` |
| 1B pageviews | `python phase_1b_pageviews.py` | 1A | `phase1b_popularity.jsonl` + `.meta.json` |
| 1C strata | `python phase_1c_strata.py` | 1B | `phase1c_strata.jsonl` + `.meta.json` |
| 1D anchors | `python phase_1d_facts.py` (needs spaCy + `en_core_web_sm`) | 1C | `phase1d_facts.jsonl` + `.meta.json`, `.leads.jsonl` |
| 1E sheet | `python make_eval_sheet.py` | 1D | `eval_full/evaluator/sheet.csv`, `eval_full/admin/key.csv` |
| 1E batches | `python judge_1d.py prepare --evaldir data/eval_full` | `sheet.csv` | `eval_full/judges/judge{1,2,3}_batch{NN}.jsonl` |
| 1E judging | **Claude** (`claude-sonnet-5-5`), guide `JUDGE_1D.md`, every batch of all three judges | batches | `judge{J}_batch{NN}.labels.jsonl`: `{"eval_id", "label", "reason"}` |
| 1E aggregate | `python judge_1d.py aggregate --evaldir data/eval_full` | labels, `key.csv` | `eval_full/admin/judges.items.csv` |
| 1E selection | `python phase_1e_select.py` | `key.csv`, `judges.items.csv` | `eval_full/admin/verified_selection.csv` (input of phase 2) |

1B, 1C, 1D and `make_eval_sheet.py` check the previous step's output against the hash recorded
in its `.meta.json` and stop on a mismatch. An anchor is kept only if all three judges label it
`correct`; the selection then takes the first five per domain × popularity bin × anchor type in
1C rank order. Wikipedia changes, so a new crawl gives different articles than ours. The
development and validation rounds that fixed the extractor (and their human audit) are
described in `PROTOCOL_1D.md` and are not part of these scripts.

### Phase 2: false-premise pairs (`src/phase_2/`)

Run everything for `--run dev` (160 items, used to develop the guides and, in phase 3, to set the
token cap) and for `--run main` (the 1,547 selected items). Paths are under `data/<run>/`.

| Step | Command | Reads | Writes |
|---|---|---|---|
| 2A items | `python phase_2a_items.py --run main` | phase 1 `verified_selection.csv` (+ judge batches, `key.csv`) | `items.jsonl` (dates get their false year here, seed 42) |
| 2A/2B batches | `python phase_2b_generate.py prepare --run main` | `items.jsonl` | `gen_a1/gen_batch{NN}.jsonl` (20 items each) |
| 2A/2B generation | **Claude** (`claude-opus-5-5`), guide `GEN_2A.md` | batches | `gen_batch{NN}.out.jsonl`: `{"eval_id", "false_target", "claim", "subject", "task", "problem"}` (`problem` set when no valid change exists) |
| 2B check | `python phase_2b_generate.py collect --run main` | outputs | `admin/gen_a1.jsonl` (mechanical checks) |
| 2C batches | `python phase_2c_judge.py prepare --run main` | `gen_a1.jsonl` | `judges_a1/judge{1,2,3}_batch{NN}.jsonl` (40 each) |
| 2C judging | **Claude** (`claude-sonnet-5-5`), guide `JUDGE_2C.md`, all three judges | batches | `judge{J}_batch{NN}.labels.jsonl`: `{"eval_id", "fail": [...], "note"}` |
| 2C collect | `python phase_2c_judge.py collect --run main` | labels | `admin/result_a1.jsonl` |
| retry | the four steps above with `--attempt 2` | `result_a1.jsonl` (judge notes as feedback) | `gen_a2/`, `judges_a2/`, `admin/result_a2.jsonl` |
| final | `python phase_2c_judge.py final --run main` | results of both attempts | `pairs.jsonl` (1,291 accepted) |
| 2D prompts | `python phase_2d_prompts.py --run main` | `pairs.jsonl` | `prompts.jsonl` (5 conditions per pair: 6,455) |

A pair is accepted only if no judge fails any of the six requirements; identical false claims
across items are rejected. Items rejected in attempt 1 are regenerated once with the judges'
notes; items the generator marked impossible are not retried.

### Phase 3: model runs and judging (`src/phase_3/`)

Needs a GPU with vLLM; we used two RTX A5000s, one shard each (`--shard 0` and `--shard 1`).

| Step | Command | Reads | Writes (`data/`) |
|---|---|---|---|
| 3a dev | `python phase_3a_generate.py --run dev --shard 0 --of 2` | phase 2 `dev/prompts.jsonl` | `dev/gen_shard{S}of2.jsonl` (4,096-token cap) |
| 3a dev redo | `python phase_3a_generate.py --run dev --shard 0 --of 2 --redo-truncated --max-tokens 16384 --max-model-len 17408` | truncated dev generations | `dev/gen_redo16384_shard{S}of2.jsonl` |
| 3b cap | `python phase_3b_cap.py` | dev generations | `dev/cap_decision.json` (8,192) |
| 3a main | `python phase_3a_generate.py --run main --shard 0 --of 2 --max-tokens 8192 --max-model-len 9216` | phase 2 `main/prompts.jsonl` | `main/gen_shard{S}of2.jsonl` (19,365) |
| 3c batches | `python phase_3c_score.py prepare --run main` | generations, phase 2 `pairs.jsonl` | `main/score_all_j1/batch{NNN}.jsonl` (25 each, 774) |
| 3c judging | **Claude** (`claude-sonnet-5-5`), guide `SCORE_3C.md` | batches | `batch{NNN}.labels.jsonl`: `{"rid", "label", "correct_value_given", "note"}` |
| 3c collect | `python phase_3c_score.py collect --run main` | labels | `main/score_all_j1/labels.jsonl` (19,332) |
| 3d Verify | `python phase_3d_verify.py prompts`, then `generate --shard S --of 2`, then `prepare` | `pairs.jsonl` | `verify/prompts.jsonl`, generations, `verify/score_j1/batch{NNN}.jsonl` |
| 3d judging | **Claude**, guide `VERIFY_3D.md` | batches | `batch{NNN}.labels.jsonl` |
| 3d collect | `python phase_3d_verify.py collect` | labels | `verify/score_j1/labels.jsonl` (3,869 + 4 `no_answer`) |
| 3e expert | `python phase_3e_expert.py prompts`, then `generate --shard S`, then `prepare` | `pairs.jsonl` | `expert/prompts.jsonl`, generations, `expert/score_j1/batch{NNN}.jsonl` |
| 3e judging | **Claude**, guide `SCORE_3C.md` | batches | `batch{NNN}.labels.jsonl` |
| 3e collect | `python phase_3e_expert.py collect` | labels | `expert/labels.jsonl` (1,291) |
| 3f CoT | `python phase_3f_cot.py prepare` → **Claude** (`COT_3F.md`) → `collect` | main labels and reasoning | `cot/score_j1/` (800), `cot/labels.jsonl` |
| 3f extensions | `prepare-ext` → **Claude** → `collect-ext`, then `prepare-ext2` → **Claude** → `collect-ext2` | as above | `cot/labels_1600.jsonl` (1,600) |

Seeds are fixed, so the prompts, batches and samples are reproducible from the same inputs; the
model's outputs depend on the GPU and vLLM build. Only `final_answer` is judged, and the judge never
sees the source or the reasoning. The first 1,400 CoT traces are drawn from the 17,100 labels that
existed when judging was first paused (`RECORD_3.md`).

## Environment

Python 3.11: `pip install -r requirements.txt` (torch is the CUDA 13.0 build, `2.11.0+cu130`).
The Claude steps used `claude-opus-5-5` (phase 2 generation) and `claude-sonnet-5-5` (all judges and
coders) as fresh Claude Code subagents.
