# Planner eval: ministral-3:3b

| Run |  |
|---|---|
| Model | ministral-3:3b |
| Dataset | planner.jsonl: 30 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | ministral-3:3b 3.27 GB |
| Date | 2026-12-11 |
| Took | 3.5 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 93.3% | ≥ 90% | pass |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 93.8% | clear requests only |
| Intent accuracy, Arabic | 92.9% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 96.7% | en or ar detected correctly |
| People F1 | 0.71 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 59.3% | same words, or none when there are none |
| Sources recall | 1.00 | required sources included (extra ones are fine) |
| Keyword recall | 1.00 | required topic words included |
| Meeting target found | 87.5% | meeting prep, change, cancel and reply |
| Unclear requests flagged | – | confidence below 0.5, so it asks |
| Clear requests flagged | 6.7% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 6.5 s | 9.3 s | 1008 | 59 | 10.7 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| chat_message → draft_email | 1 |
| task → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p109 | chat_message | draft_email | 0.80 |
| p121 | task | ask | 0.80 |
