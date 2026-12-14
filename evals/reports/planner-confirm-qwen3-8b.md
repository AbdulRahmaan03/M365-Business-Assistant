# Planner eval: qwen3:8b

| Run |  |
|---|---|
| Model | qwen3:8b |
| Dataset | planner.jsonl: 150 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | qwen3:8b 6.68 GB |
| Date | 2026-12-11 |
| Took | 32.8 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 95.7% | ≥ 90% | pass |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 95.5% | clear requests only |
| Intent accuracy, Arabic | 96.2% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 99.3% | en or ar detected correctly |
| People F1 | 0.84 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 74.6% | same words, or none when there are none |
| Sources recall | 1.00 | required sources included (extra ones are fine) |
| Keyword recall | 1.00 | required topic words included |
| Meeting target found | 83.3% | meeting prep, change, cancel and reply |
| Unclear requests flagged | 20.0% | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 13.7 s | 17.9 s | 1001 | 55 | 5.2 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| other → ask | 2 |
| briefing → ask | 1 |
| meeting_prep → briefing | 1 |
| draft_email → ask | 1 |
| chat_message → draft_email | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p008 | briefing | ask | 0.85 |
| p010 | meeting_prep | briefing | 0.95 |
| p065 | draft_email | ask | 0.90 |
| p070 | unclear: draft_email | draft_email | 0.50 |
| p090 | unclear: meeting_update | meeting_update | 0.50 |
| p098 | unclear: meeting_cancel | meeting_cancel | 0.50 |
| p109 | chat_message | draft_email | 0.85 |
| p141 | other | ask | 0.80 |
| p143 | other | ask | 0.90 |
| p144 | unclear: other | other | 0.50 |
| p146 | unclear: other | briefing | 0.90 |
| p147 | unclear: other | task | 0.60 |
| p148 | unclear: other | other | 0.50 |
| p150 | unclear: other | other | 0.80 |
