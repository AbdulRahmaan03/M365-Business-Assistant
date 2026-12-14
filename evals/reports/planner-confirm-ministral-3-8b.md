# Planner eval: ministral-3:8b

| Run |  |
|---|---|
| Model | ministral-3:8b |
| Dataset | planner.jsonl: 150 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | ministral-3:8b 6.68 GB |
| Date | 2026-12-11 |
| Took | 38.7 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 94.3% | ≥ 90% | pass |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 94.3% | clear requests only |
| Intent accuracy, Arabic | 94.2% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 100.0% | en or ar detected correctly |
| People F1 | 0.95 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 93.3% | same words, or none when there are none |
| Sources recall | 0.96 | required sources included (extra ones are fine) |
| Keyword recall | 1.00 | required topic words included |
| Meeting target found | 93.3% | meeting prep, change, cancel and reply |
| Unclear requests flagged | 50.0% | confidence below 0.5, so it asks |
| Clear requests flagged | 0.7% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 16.1 s | 18.9 s | 1009 | 66 | 4.8 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| other → ask | 2 |
| briefing → ask | 1 |
| meeting_prep → briefing | 1 |
| ask → followups | 1 |
| summarise → ask | 1 |
| draft_email → ask | 1 |
| invite_response → meeting_update | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p008 | briefing | ask | 0.90 |
| p010 | meeting_prep | briefing | 0.95 |
| p033 | ask | followups | 0.90 |
| p059 | summarise | ask | 0.90 |
| p065 | draft_email | ask | 0.90 |
| p070 | unclear: draft_email | draft_email | 0.90 |
| p090 | unclear: meeting_update | meeting_update | 0.90 |
| p105 | invite_response | meeting_update | 0.90 |
| p141 | other | ask | 0.90 |
| p143 | other | ask | 0.90 |
| p144 | unclear: other | help | 1.00 |
| p146 | unclear: other | briefing | 0.95 |
| p149 | unclear: other | chat_message | 0.90 |
