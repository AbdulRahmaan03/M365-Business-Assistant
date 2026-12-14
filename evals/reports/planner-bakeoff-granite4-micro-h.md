# Planner eval: granite4:micro-h

| Run |  |
|---|---|
| Model | granite4:micro-h |
| Dataset | planner.jsonl: 30 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | granite4:micro-h 2.24 GB |
| Date | 2026-12-11 |
| Took | 13.0 min |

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
| Language | 100.0% | en or ar detected correctly |
| People F1 | 0.80 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 66.7% | same words, or none when there are none |
| Sources recall | 0.50 | required sources included (extra ones are fine) |
| Keyword recall | 0.40 | required topic words included |
| Meeting target found | 75.0% | meeting prep, change, cancel and reply |
| Unclear requests flagged | – | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 26.3 s | 28.2 s | 1034 | 41 | 12.8 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| task → ask | 1 |
| other → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p121 | task | ask | 0.95 |
| p141 | other | ask | 0.95 |
