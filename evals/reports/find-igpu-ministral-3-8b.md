# Find fast path eval: ministral-3:8b

| Run |  |
|---|---|
| Model | ministral-3:8b |
| Dataset | planner.jsonl: 150 of 150 cases, 574e9b5fcdb9 |
| Ollama | 0.40.24, context 8192 tokens |
| Model memory | ministral-3:8b 6.52 GB |
| Date | 2026-12-21 |
| Took | 4.8 min |

## Gates (03 §3)

| Check | Fast path | Full planner | Gate |  |
|---|---|---|---|---|
| Other requests sent to the fast path | 0 of 134 | – | none | pass |
| People F1 | 0.92 | 0.92 | not worse | pass |
| Time phrase | 100.0% | 100.0% | not worse | pass |
| Sources recall | 1.00 | 1.00 | not worse | pass |
| Keyword recall | 1.00 | 1.00 | not worse | pass |
| Language | 100.0% | 100.0% | not worse | pass |
| Requests where only the planner's plan finds DemoCo emails | 0 of 16 | – | none | pass |
| p90 | 6.8 s | 14.2 s | ≤ 8.0 s | pass |

Both plans find the same first email for 16 of 16 requests (find on DemoCo, as its pilot user).

## Routing: code, on every case

| Intent | Cases | Fast path |
|---|---|---|
| ask | 18 | 0 |
| briefing | 8 | 0 |
| chat_message | 8 | 0 |
| draft_email | 15 | 0 |
| find | 16 | 16 |
| followups | 8 | 0 |
| help | 3 | 0 |
| invite_response | 8 | 0 |
| meeting_cancel | 7 | 0 |
| meeting_create | 9 | 0 |
| meeting_prep | 8 | 0 |
| meeting_update | 9 | 0 |
| memory | 6 | 0 |
| other | 10 | 0 |
| summarise | 10 | 0 |
| task | 7 | 0 |

Find requests that miss the fast path: none.

Retrieval questions that take the fast path: 11 of 100 (F01-1, F01-3, F04-1, F04-3, F20-3, F22-2, F22-3, N04, N09, N14, N19).

## Speed on this PC

|  | p50 | p90 | Prompt tokens (mean) | Output tokens (mean) | Valid JSON first time |
|---|---|---|---|---|---|
| Fast path | 5.4 s | 6.8 s | 346 | 30 | 100.0% |
| Full planner | 12.5 s | 14.2 s | 1008 | 70 | 100.0% |

## Cases: people · time phrase · keywords

| Case | Fast path | Full planner | Emails found | Same first | Fast | Planner |
|---|---|---|---|---|---|---|
| p017 | Ahmed · – · latest, proposal | Ahmed · – · latest, proposal, proposal, latest proposal | 3 / 3 | yes | 5.1 s | 13.8 s |
| p018 | – · – · annual budget, document, discussed | – · – · annual, budget, discussed | 10 / 10 | yes | 5.8 s | 12.5 s |
| p019 | – · – · Dune Packaging, invoice, bill | – · – · Dune, Packaging, invoice, factura | 10 / 10 | yes | 5.8 s | 11.6 s |
| p020 | – · – · safety, audit, report | – · – · safety, audit, report | 1 / 1 | yes | 5.3 s | 11.8 s |
| p021 | Khalid · – · racking | Khalid · – · racking | 1 / 1 | yes | 5.1 s | 10.0 s |
| p022 | – · – · Excel, dispatch schedule | – · – · Excel, dispatch, schedule | 10 / 10 | yes | 4.9 s | 11.9 s |
| p023 | Tariq · – · truck, 7 | Tariq · – · truck, 7, شاحنة, سبعة | 3 / 3 | yes | 5.8 s | 13.9 s |
| p024 | – · – · quote, shipping, cartons | – · – · quote, shipping, cartons | 10 / 10 | yes | 4.6 s | 10.4 s |
| p025 | HR · last month · leave policy | HR · last month · leave policy, policy, leave | 0 / 0 | yes | 4.8 s | 13.0 s |
| p026 | – · – · warehouse, expansion, project plan | – · – · warehouse, expansion, project, plan | 10 / 10 | yes | 6.1 s | 11.2 s |
| p027 | أحمد · – · عرض, offer | أحمد · – · عرض, عرض تقديمي, presentation, proposal | 0 / 0 | yes | 5.0 s | 12.5 s |
| p028 | – · – · ميزانية سنوية, budget | – · – · الميزانية, السنوية, budget, annual | 2 / 2 | yes | 5.4 s | 12.1 s |
| p029 | ريم · – · عقد, contract, Falcon Freight, freight | ريم · – · عقد, Falcon Freight, contract, فالكون فرييت | 0 / 0 | yes | 6.8 s | 13.2 s |
| p030 | – · – · فاتورة, invoice, Dune Packaging | – · – · فاتورة, Dune Packaging, invoice, بيل | 7 / 7 | yes | 5.7 s | 14.2 s |
| p031 | – · – · الكتيب, العربي, new, manual | – · – · الكتيب, العربي, new, manual, guide | 10 / 10 | yes | 5.8 s | 14.3 s |
| p032 | حمد · – · الجرد السنوي, annual review | حمد · – · الجرد السنوي, annual review | 0 / 0 | yes | 7.0 s | 13.9 s |
