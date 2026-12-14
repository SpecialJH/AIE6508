# Phase 1D protocol: anchor definitions, development, validation gate

Fixed before the property extractor was revised and before any validation sample was drawn; 1A–1C are
frozen and not revisited. Every later change is a recorded amendment with its reason (A1–A6).

**Why.** The first pilot (341/342 items, 926 leads; automatic audit 81.2 % OK) had property items that
were cue nouns, adjectives, title words, figurative uses, one-off events or temporal units: about half
usable in humanities and mathematics, about 70 % in sciences. Property cues are rare in some domains
(mathematics 0.06, literature 0.10, philosophy 0.11 vs 0.25 overall), so the strict quota selected errors.

## 1. Anchor definitions

The three anchor types are kinds of knowledge, not a quality ranking.

| Anchor | Definition | Target span (`anchor_target`) |
|---|---|---|
| date | temporal fact: when something happened or began | the year / century expression |
| attribution | relational fact: who discovered, made, named, founded … | the agent's name |
| property | general or stable characteristic of the subject (below) | the cue verb, or the quantity |

**Property.** A falsifiable claim describing a general or stable functional, quantitative or structural
characteristic of the article's subject, not a specific episodic event; the subject need only be
identifiable given the lead. Subtype per item (`property_subtype`): **functional** (what the subject does
in general: "telomerase lengthens telomeres") or **quantitative** (a measured attribute: "140 cm in
diameter", "half-life of 24 hours"). **Excluded:** age ("10,000 years old"), temporal reference ("150
years ago"), duration of a one-off event ("a strike lasting 19 days"), specific events.

**Operational definition** (a predefined subset, precision over coverage):

1. Candidates: the existing `PROPERTY_RE` cue list and number + unit pattern; no new cue families.
2. spaCy POS + dependency filter. Functional: the cue is a verb, outside any title or proper-noun span, in
   a clause without episodic markers (tense alone never decides). Quantitative: the quantity attaches to
   an attribute (*period, half-life, diameter, long, thick, across, wide, high*), not to
   *ago / after / before / old / age*. If the relation cannot be established syntactically: rejected.
3. Semantic validation (literal vs figurative, truth) is not done in 1D.

## 2. Quotas, development, validation, gate

- **Quotas:** 5/5/5 per cell, reserve factor 1.5 (8/8/8; changed in A5). Strict: a shortfall is never
  filled with another anchor. No quota per property subtype. Shortfalls are recorded, not repaired.
- **Development:** rule changes on development data only (v1 = the 926 pilot leads); regression tests on
  known cases; then extractor hash, Python, spaCy and model versions are frozen. A spaCy or model version
  change after the freeze restarts validation.
- **Validation sample:** frozen extractor, `--exclude-cache` on all development caches, each cell walked
  in fixed 1C rank order, `--limit-per-stratum 1`. Not a random sample: new items from a fixed ordering.
  A property subtype with < 30 items gets a supplement (`--limit-per-stratum 2`).
- **Independence:** documents via `--exclude-cache`; evaluation via the rule that a validation sample
  decides the gate once. On failure it becomes development data and a new sample is drawn.
- **Gate (original):** precision = N_correct / N_evaluated ≥ 0.80 for date, attribution,
  property–functional and property–quantitative separately; Wilson 95 % reported, not the criterion
  (24/30 = 0.80 ≈ 0.63–0.90). An engineering gate for the full run, not a benchmark-quality claim.
- **Labels** (first that applies): 1 `unusable` (incomplete or unverifiable with the lead), 2 `wrong_type`,
  3 `span_wrong`, 4 `correct`. Evaluators see sentence, lead, `anchor_target`, anchor type; not extractor
  internals, other labels, domain or bin. Random order, fixed seed; Cohen's κ on a subset.

## 3. Amendments

**A1, development round 2 (before validation).** Figurative optics verbs, cues inside named terms and
purposes of past actions survived round 1. Added `semantic_selectional_restriction` (*reflect, refract,
scatter* only with a physical argument), `naming_term`, `purpose_of_past_action`; the "one-off event
object" marker was not implemented. Stopping rule: further rules only for structural violations of §1.
Accepted: functional property is in effect a science / engineering anchor (articles with an accepted cue
~2–6 % in mathematics, music, economics, literature, philosophy vs ~25–27 % in sciences).

**A2, freeze (before validation).** Regression tests 64/64; development set v2: 2,148 pageids; validation
meta must show `excluded_overlap = 0`. Property shortfall accepted, reported as sampling vs extraction.

**A3, supplement and sheet (before any val1 item was read).** val1: 337 items (date 113, attribution 112,
functional 89, quantitative 23). Quantitative < 30, so every new quantitative item from a separate
`--limit-per-stratum 2` run was added (lim3, … if still < 30); other groups use val1 alone; no pageid
twice. `make_eval_sheet.py` shuffles with seed 42 and hides domain, bin, pageid, title and origin; κ subset
15 per group, seed 42. Quantitative yield in val1: 23 / 1,804 articles read ≈ 1.3 %.

**A4, val1 returned to development; LLM judges.** The 361-item sheet (val1 337 + lim2 24) showed structural
errors on opening; a development reading counted attribution 31/112, functional 23/89, quantitative 8/47,
date 11/113 clear errors. No gate decision; development set v3: 5,668 pageids. Round 3: attribution
relation whitelist; years rejected as measurements, identifiers, citations or name parts; property subject
must not be clearly another entity; `anchor_conversion`. `JUDGE_1D.md` became the single guide (`wrong_type`
includes facts not about the subject). Gate: three independent LLM judges (batches of 40, fresh context),
majority label, every group n ≥ 30 and ≥ 0.80, then a 50-item human check (13/13/12/12, seed 42); this was
superseded by A5 before use. Stage 1E: an item enters phase 2 only if all three judges label it `correct`;
phase 2 takes the first five verified items per cell × anchor in 1C rank order; fewer is a shortfall.

**A5, val2 returned to development; two-stage QA.** val2 (352 items, three Opus judges), majority precision
date 0.773, attribution 0.809, functional 0.607, quantitative 0.729: failed. Causes: range endpoints as
spans (14/110 dates, 6/48 quantities), facts of other entities, titles as attribution spans.
- *Gate 1* (diagnostic only): judge-majority precision of raw 1D items, with Wilson interval and κ.
- *Gate 2* (decisive): blind human audit of 100 1E-unanimous items, 25 per group, seed 42, O / X / ?
  (? counts as X). Pass: ≤ 5 X in total and ≤ 2 X in any group.
- *1E judge: Sonnet*, by a rule fixed before any Sonnet label was read (EFA ≤ 2 % and ≤ 2 per group,
  ΔV ≥ 0). Unanimous accepts of 352: Opus 248, Sonnet 261 (both 238; κ 0.766); Sonnet extra false accepts
  1/261, ΔV = +12, shared errors 0/30.
- *Reviewer calibration waived* by the researcher (calibration sheet: 24/24 marked O).
- *Round 4:* `range_out_of_scope`, `purpose_subject_not_topic`, title stripping in attribution. In-sample
  on val2 (not validation): date 0.773 → 0.848, attribution 0.809 → 0.840, functional 0.607 → 0.667,
  quantitative 0.729 → 0.833; 4 correct items lost.
- *Reserve per anchor* (5 / p₋ candidates per 5 verified, p₋ = Wilson lower bound of the Sonnet pass
  rate): date 1.5, attribution 1.5, property 2.0 (8/8/10 per cell). Development set v4: 9,994 pageids.
  val3: `--limit-per-stratum 2`, all development caches excluded.

**A6, full run (before any phase-2 output).** Shortfall is not filled: moving items, relaxing judges or
redrawing reserve would select after seeing 1E. Popularity is continuous; effects are estimated per anchor
or with anchor and domain as fixed effects (anchor-share spread across bins up to 0.357). Property is
estimated across domains, not per cell. Sensitivity: (i) the 65 property-full cells, (ii) the 52 all-full
cells, (iii) functional and quantitative separately.

## 4. Outcome

**val3, Gate 2 (human audit):** 100/100 O, 0 X; Wilson 95 % per group [0.8668, 1], pooled [0.963, 1]. Pass.

**Full 1D + 1E** (2,794 items, three Sonnet judges):

| Group | Gate 1: majority precision [Wilson 95 %] | 1E: unanimous `correct` |
|---|---|---|
| date | 0.869 [0.845, 0.889] | 736/907 (0.812) |
| attribution | 0.801 [0.774, 0.826] | 695/906 (0.767) |
| functional | 0.588 [0.552, 0.623] | 387/750 (0.516) |
| quantitative | 0.788 [0.731, 0.836] | 167/231 (0.723) |

**Selection (`phase_1e_select.py`):** 1,547 of 1,710 slots. Cells with all five: date 105/114 (shortfall
11), attribution 100/114 (20), property 65/114 (132); all three full in 52/114. No property item in
literature|2, philosophy|1, psychology|1.

## 5. Limitations

- Reviewer calibration was waived, so Gate 2 is weaker evidence than its definition suggests; it covers
  1E-accepted items only, and 25 per group cannot show 95 % precision.
- The judges are the same model family as the assistant that wrote the extractor; unanimous LLM agreement
  may favour explicit, unambiguous facts.
- Property premises that survive verification are scarce in humanities and social-science leads.
- Full-run articles overlap development set v4 (2,170 articles) and val3 (323).
