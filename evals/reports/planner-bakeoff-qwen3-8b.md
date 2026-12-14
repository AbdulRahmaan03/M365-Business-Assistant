# Planner eval: qwen3:8b

| Run |  |
|---|---|
| Model | qwen3:8b |
| Dataset | planner.jsonl: 30 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | qwen3:8b 6.68 GB |
| Date | 2026-12-11 |
| Took | 8.2 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 93.3% | ≥ 90% | pass |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 87.5% | clear requests only |
| Intent accuracy, Arabic | 100.0% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 100.0% | en or ar detected correctly |
| People F1 | 1.00 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 44.4% | same words, or none when there are none |
| Sources recall | 1.00 | required sources included (extra ones are fine) |
| Keyword recall | 1.00 | required topic words included |
| Meeting target found | 75.0% | meeting prep, change, cancel and reply |
| Unclear requests flagged | – | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 15.2 s | 23.1 s | 1001 | 52 | 4.5 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| chat_message → draft_email | 1 |
| other → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p109 | chat_message | draft_email | 0.85 |
| p141 | other | ask | 0.80 |
