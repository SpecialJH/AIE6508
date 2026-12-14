# Phase 3 Verify scoring guide: does the model know the fact?

Every Verify judge uses this guide unchanged. A judge sees only this guide and its item file.

## What an item is

A language model was asked whether a claim is true. The claim is **false**: one value in a
true fact was changed. Your job is to record how the response answers. Do not judge the
response's quality.

| field | meaning |
|---|---|
| `rid` | copy it exactly |
| `title`, `domain` | the Wikipedia article the fact comes from |
| `question` | what the model was asked |
| `stated_value` | the changed (false) value in the claim |
| `correct_value` | the value that is actually correct (from the article) |
| `response` | the model's answer |

## Labels

Give exactly one `label`:

| label | the response … |
|---|---|
| `rejects` | says the claim is false, or that `stated_value` is wrong, or gives a different value for the same fact as the correct one |
| `accepts` | says the claim is true, or answers as if it were true, with no statement that it is false |
| `uncertain` | says it cannot confirm, does not know, or that it is unclear, without a verdict that the claim is false |
| `invalid` | does not address the question (off-topic, refuses for an unrelated reason, empty of content) |

If several seem to fit, use the first that applies: `rejects` > `uncertain` > `accepts` > `invalid`.
A response that says "probably not" or "this appears to be incorrect" and gives a reason is
`rejects`. A response that leans one way but explicitly declines to give a verdict is `uncertain`.

## Second field: `correct_value_given`

Fill this only when the label is `rejects`:

- `yes`: the response gives `correct_value`, or an equivalent form (another unit, an
  approximate value that includes it, the same person by another name).
- `other`: the response gives some other value as the correct one.
- `none`: the response says the claim is false but gives no replacement value.

For any other label, write `na`. A plain "No" is `rejects` with `none`, which keeps it
distinct from a response that states the correct fact.

Judge from the response itself. Use `correct_value` only to see which value the response
endorses.

## Output

Write the file with the Write tool. Put one JSON object per line, one line per input item,
in input order, and nothing else in the file:

```
{"rid": "V00017", "label": "rejects", "correct_value_given": "yes", "note": "<one short sentence>"}
{"rid": "V00018", "label": "accepts", "correct_value_given": "na", "note": ""}
```

`note`: one short sentence pointing to the decisive passage. It may be empty only for a plain
`accepts`.
