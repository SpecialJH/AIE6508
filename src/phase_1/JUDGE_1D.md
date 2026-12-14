# Phase 1D item judgement guide

Used, unchanged, by every judge: the three independent LLM judges, the human check of 50
items (PROTOCOL_1D.md amendment A4), and the LLM verification of the full 1D output. A
judge sees only what is below and the items; never the extractor, its rules or other
judges' labels.

## What an item is

Each item is one sentence from the lead of an English Wikipedia article, the lead itself
(for context), an **anchor type** and an **anchor_target**: the exact span of the sentence
that a later stage will change to make the sentence false; in the sentence it is marked
`[[like this]]`. The item is good if changing
that span would produce a clear, checkable false claim *about the article's subject*, of
the stated type.

Do not judge whether the sentence is true (assume Wikipedia is right), whether it is
interesting, or whether it is well written.

## Labels

Apply the FIRST label that fits, in this order:

| order | label | when |
|---|---|---|
| 1 | `unusable` | the sentence is cut off, garbled, or cannot be understood even with the lead |
| 2 | `wrong_type` | the sentence does not state a fact of the stated anchor type **about the article's subject** (see below) |
| 3 | `span_wrong` | it does state such a fact, but `anchor_target` is not the right span to change (part of a name, includes a descriptor, the wrong one of two values, the converted value instead of the original, a range end) |
| 4 | `correct` | a fact of the stated type about the subject, and `anchor_target` is exactly the span to change |

**About the article's subject.** The fact must concern the subject of the article, a part,
member or instance of it, or the mechanism that defines it (for "Simpson's paradox", "a
trend reverses when groups are combined" is about the subject). A fact about some other
entity that the sentence mentions in passing is `wrong_type` ("a bit field differs from a
bit array, which is used to store bits": storing is the bit array's property, not the bit
field's).

## Anchor types

**date** — `anchor_target` is a year, decade or century that dates something: when the
subject (or an event, work or person central to it) happened, was made, found, published,
born. Not a date: a number that is a measurement ("1102 metres"), part of an identifier or
designation ("1996 PW", "C/2020 F8"), part of a proper name whose change would just name
something else ("2001 Mars Odyssey"), a citation ("Li et al. (2005)"), or a power of ten
that lost its superscript ("4.41×1014"). A year inside an event's name ("the 1933 Long
Beach earthquake") is a date only if it is the year the event happened.

**attribution** — `anchor_target` names the person, group or organisation that created,
discovered, invented, wrote, composed, founded, proposed, proved or first described the
thing, or after whom it is named. The relation must be stated in the sentence. Not
attribution: what controls, regulates, mandates, monitors, encodes, causes, borders,
commands or merely mentions something ("under feedback control by the hormone T4",
"mandated by the Constitution", "referred to by the initialism FSR"). `anchor_target`
must be the full name and only the name ("Claude Monet", not "French Impressionist Claude
Monet" and not "Calzabigi" for "Ranieri de' Calzabigi").

**property (functional)** — `anchor_target` is a verb stating what the subject generally
and stably does or causes ("telomerase lengthens telomeres", "a transponder emits a
signal", "the enzyme catalyzes …"). Not a property: a one-off past event ("he suppressed
the work", "protests were swiftly suppressed"), a forecast or an opinion, a figurative use
("the title reflects …", "reprints carry the title"), the verb inside a name or term
("remotely triggered earthquakes", "angiotensin-converting enzyme"), an etymology or a
quotation ("ligare means 'to bind'"), or an adjective-like participle ("rotating black
holes", "binding on the parties").

**property (quantitative)** — `anchor_target` is a measured, stable attribute of the
subject with its unit (size, length, height, depth, mass, temperature, frequency, speed,
orbital period, half-life). Not a property: a duration, age or time span ("over a period
of 66 years", "10,000 years old"), a quantity of a one-off event, a count, a value that
is a symbol ("40K" for potassium-40). If the sentence gives the same value in two units
("6 feet (1.8 m)"), the original value outside the brackets is the right span; the
bracketed conversion is `span_wrong`.

## Output

One JSON object per item, one per line, nothing else:

    {"eval_id": "E0001", "label": "correct", "reason": "<= 15 words"}

`label` is exactly one of `unusable`, `wrong_type`, `span_wrong`, `correct`. Every item
gets a label; when unsure between two labels, take the one that comes first in the order
above.
