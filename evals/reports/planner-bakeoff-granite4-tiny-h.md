# Planner eval: granite4:tiny-h

| Run |  |
|---|---|
| Model | granite4:tiny-h |
| Dataset | planner.jsonl: 30 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | granite4:tiny-h 4.48 GB |
| Date | 2026-12-11 |
| Took | 9.2 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 86.7% | ≥ 90% | fail |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 87.5% | clear requests only |
| Intent accuracy, Arabic | 85.7% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 100.0% | en or ar detected correctly |
| People F1 | 0.88 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 74.1% | same words, or none when there are none |
| Sources recall | 1.00 | required sources included (extra ones are fine) |
| Keyword recall | 0.60 | required topic words included |
| Meeting target found | 100.0% | meeting prep, change, cancel and reply |
| Unclear requests flagged | – | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 18.4 s | 20.1 s | 1034 | 57 | 22.1 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| chat_message → ask | 1 |
| task → meeting_create | 1 |
| followups → ask | 1 |
| other → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p109 | chat_message | ask | 0.90 |
| p121 | task | meeting_create | 0.90 |
| p129 | followups | ask | 0.90 |
| p141 | other | ask | 0.90 |
