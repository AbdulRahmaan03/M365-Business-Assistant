# Planner eval: hermes3:8b

| Run |  |
|---|---|
| Model | hermes3:8b |
| Dataset | planner.jsonl: 150 of 150 cases, bfd26530a3ec |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | hermes3:8b 6.0 GB, nomic-embed-text:latest 0.39 GB |
| Date | 2026-12-11 |
| Took | 28.6 min |

## Gates (03 §9 and §10)

| Metric | Result | Gate |  |
|---|---|---|---|
| Intent accuracy, clear requests | 85.0% | ≥ 90% | fail |
| Valid JSON first time | 100.0% | ≥ 98% | pass |

## Scores

| Metric | Result | What it means |
|---|---|---|
| Intent accuracy, English | 86.4% | clear requests only |
| Intent accuracy, Arabic | 82.7% | clear requests only |
| Valid JSON after one repair | 100.0% |  |
| Language | 99.3% | en or ar detected correctly |
| People F1 | 0.84 | names as written; 'Sarah' matches 'Sarah Collins' |
| Time phrase | 88.1% | same words, or none when there are none |
| Sources recall | 0.89 | required sources included (extra ones are fine) |
| Keyword recall | 0.93 | required topic words included |
| Meeting target found | 16.7% | meeting prep, change, cancel and reply |
| Unclear requests flagged | 30.0% | confidence below 0.5, so it asks |
| Clear requests flagged | 0.0% | lower is better: needless questions |

## Speed on this PC

| p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Generation |
|---|---|---|---|---|
| 11.6 s | 14.2 s | 712 | 57 | 5.8 tokens/s |

## Intent mistakes

| Expected → got | Count |
|---|---|
| ask → find | 5 |
| meeting_prep → briefing | 2 |
| ask → summarise | 2 |
| ask → other | 2 |
| memory → help | 2 |
| briefing → followups | 1 |
| ask → invite_response | 1 |
| ask → meeting_create | 1 |
| draft_email → find | 1 |
| invite_response → meeting_cancel | 1 |
| chat_message → draft_email | 1 |
| chat_message → ask | 1 |
| task → memory | 1 |

## Cases to look at

| Case | Expected | Got | Confidence |
|---|---|---|---|
| p008 | briefing | followups | 0.80 |
| p010 | meeting_prep | briefing | 0.90 |
| p011 | meeting_prep | briefing | 0.95 |
| p033 | ask | summarise | 0.90 |
| p036 | ask | invite_response | 0.90 |
| p039 | ask | find | 0.90 |
| p040 | ask | find | 0.90 |
| p041 | ask | find | 0.90 |
| p043 | ask | summarise | 0.90 |
| p045 | ask | other | 0.90 |
| p046 | ask | other | 0.80 |
| p048 | ask | find | 0.90 |
| p049 | ask | meeting_create | 0.95 |
| p050 | ask | find | 0.90 |
| p064 | draft_email | find | 0.90 |
| p070 | unclear: draft_email | invite_response | 0.90 |
| p090 | unclear: meeting_update | meeting_update | 0.90 |
| p098 | unclear: meeting_cancel | meeting_cancel | 0.90 |
| p107 | invite_response | meeting_cancel | 0.95 |
| p109 | chat_message | draft_email | 0.90 |
| p113 | chat_message | ask | 0.90 |
| p121 | task | memory | 0.90 |
| p135 | memory | help | 0.90 |
| p137 | memory | help | 1.00 |
| p145 | unclear: other | draft_email | 0.90 |
| p146 | unclear: other | briefing | 0.90 |
| p149 | unclear: other | chat_message | 0.90 |
| p150 | unclear: other | other | 0.70 |
