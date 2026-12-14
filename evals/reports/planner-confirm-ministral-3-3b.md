# Planner eval: ministral-3:3b

| Run |  |
|---|---|
| Model | ministral-3:3b |
| Dataset | planner.jsonl: 150 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | ministral-3:3b 3.27 GB |
| Date | 2026-12-11 |
| Took | 14.9 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 88.6% | ≥ 90% | fail |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 88.6% | clear requests only |
| Intent accuracy, Arabic | 88.5% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 97.3% | en or ar detected correctly |
| People F1 | 0.70 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 82.8% | same words, or none when there are none |
| Sources recall | 0.85 | required sources included (extra ones are fine) |
| Keyword recall | 0.90 | required topic words included |
| Meeting target found | 80.0% | meeting prep, change, cancel and reply |
| Unclear requests flagged | 60.0% | confidence below 0.5, so it asks |
| Clear requests flagged | 5.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 5.8 s | 8.3 s | 1009 | 57 | 10.8 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| meeting_prep → briefing | 2 |
| chat_message → ask | 2 |
| briefing → ask | 1 |
| ask → find | 1 |
| summarise → other | 1 |
| summarise → ask | 1 |
| draft_email → ask | 1 |
| meeting_update → meeting_create | 1 |
| meeting_cancel → other | 1 |
| invite_response → meeting_update | 1 |
| chat_message → draft_email | 1 |
| task → ask | 1 |
| followups → ask | 1 |
| other → ask | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p008 | briefing | ask | 0.80 |
| p010 | meeting_prep | briefing | 0.00 |
| p016 | meeting_prep | briefing | 0.90 |
| p049 | ask | find | 0.80 |
| p053 | summarise | other | 0.00 |
| p059 | summarise | ask | 0.80 |
| p065 | draft_email | ask | 0.90 |
| p070 | unclear: draft_email | draft_email | 0.50 |
| p088 | meeting_update | meeting_create | 0.80 |
| p097 | meeting_cancel | other | 0.30 |
| p098 | unclear: meeting_cancel | meeting_cancel | 0.50 |
| p105 | invite_response | meeting_update | 0.90 |
| p109 | chat_message | draft_email | 0.80 |
| p110 | chat_message | ask | 0.80 |
| p113 | chat_message | ask | 0.80 |
| p121 | task | ask | 0.80 |
| p126 | followups | ask | 0.80 |
| p143 | other | ask | 0.80 |
| p144 | unclear: other | help | 1.00 |
| p149 | unclear: other | draft_email | 0.50 |
