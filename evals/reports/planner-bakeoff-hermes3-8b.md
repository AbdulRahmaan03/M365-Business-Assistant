# Planner eval: hermes3:8b

| Run |  |
|---|---|
| Model | hermes3:8b |
| Dataset | planner.jsonl: 30 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | hermes3:8b 6.0 GB |
| Date | 2026-12-11 |
| Took | 7.0 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 86.7% | ≥ 90% | fail |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 93.8% | clear requests only |
| Intent accuracy, Arabic | 78.6% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 100.0% | en or ar detected correctly |
| People F1 | 0.82 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 88.9% | same words, or none when there are none |
| Sources recall | 1.00 | required sources included (extra ones are fine) |
| Keyword recall | 1.00 | required topic words included |
| Meeting target found | 100.0% | meeting prep, change, cancel and reply |
| Unclear requests flagged | – | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 12.7 s | 15.1 s | 990 | 68 | 6.1 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| summarise → briefing | 1 |
| meeting_cancel → meeting_update | 1 |
| task → briefing | 1 |
| other → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p057 | summarise | briefing | 0.90 |
| p099 | meeting_cancel | meeting_update | 0.95 |
| p121 | task | briefing | 0.95 |
| p141 | other | ask | 1.00 |
