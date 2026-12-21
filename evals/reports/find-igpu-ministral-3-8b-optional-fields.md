# Find fast path eval: ministral-3:8b

| Run |  |
|---|---|
| Model | ministral-3:8b |
| Dataset | planner.jsonl: 150 of 150 cases, 574e9b5fcdb9 |
| Ollama | 0.40.24, context 8192 tokens |
| Model memory | ministral-3:8b 6.52 GB |
| Date | 2026-12-21 |
| Took | 4.7 min |

## Gates (03 §3)

| Check | Fast path | Full planner | Gate |  |
|---|---|---|---|---|
| Other requests sent to the fast path | 0 of 134 | – | none | pass |
| People F1 | 0.92 | 0.92 | not worse | pass |
| Time phrase | 100.0% | 100.0% | not worse | pass |
| Sources recall | 1.00 | 1.00 | not worse | pass |
| Keyword recall | 0.62 | 1.00 | not worse | fail |
| Language | 100.0% | 100.0% | not worse | pass |
| p90 | 6.8 s | 14.8 s | ≤ 8.0 s | pass |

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
| Fast path | 4.4 s | 6.8 s | 299 | 17 | 100.0% |
| Full planner | 12.8 s | 14.8 s | 1008 | 69 | 100.0% |

## Cases: people · time phrase · keywords

| Case | Fast path | Full planner | Fast | Planner |
|---|---|---|---|---|
| p017 | Ahmed · – · proposal, latest | Ahmed · – · proposal, latest | 6.8 s | 22.6 s |
| p018 | – · – · – | – · – · document, discussed, annual, budget | 2.1 s | 12.7 s |
| p019 | – · – · – | – · – · Dune, Packaging, invoice, factura | 1.0 s | 11.7 s |
| p020 | – · – · – | – · – · safety, audit, report | 4.4 s | 12.5 s |
| p021 | Khalid · – · emails, racking, email, rack | Khalid · – · racking | 5.9 s | 10.1 s |
| p022 | – · – · Excel, dispatch schedule, schedule, dispatch | – · – · Excel, dispatch, schedule | 3.8 s | 12.4 s |
| p023 | Tariq · – · truck, 7, camion, camión | Tariq · – · truck, 7, شاحنة, سبعة | 5.5 s | 14.0 s |
| p024 | – · – · – | – · – · quote, shipping, cartons | 4.2 s | 11.1 s |
| p025 | HR · last month · leave policy, policy | HR · last month · leave policy, policy, leave | 5.5 s | 13.6 s |
| p026 | – · – · – | – · – · warehouse, expansion, project, plan | 1.1 s | 11.6 s |
| p027 | أحمد · – · عرض, offer | أحمد · – · عرض, عرض تقديمي, presentation, proposal | 4.1 s | 13.1 s |
| p028 | – · – · – | – · – · الميزانية, السنوية, budget, annual | 1.1 s | 12.8 s |
| p029 | ريم · – · عقد, contract, Falcon Freight, freight | ريم · – · عقد, Falcon Freight, contract, فالكون فرييت | 5.7 s | 13.8 s |
| p030 | – · – · فاتورة, invoice, Dune Packaging | – · – · فاتورة, Dune Packaging, invoice, بيل | 4.4 s | 14.8 s |
| p031 | – · – · الكتيب, الكتاب, manual, new, newest, latest, Arabic, العربي | – · – · الكتيب, العربي, new, manual, guide | 6.8 s | 14.1 s |
| p032 | حمد · – · الجرد السنوي, annual inventory | حمد · – · الجرد السنوي, annual review | 5.2 s | 14.0 s |
