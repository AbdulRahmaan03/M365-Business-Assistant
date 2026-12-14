# Retrieval eval: bge-m3

| Run |  |
|---|---|
| Embedding model | bge-m3 |
| Dataset | retrieval.jsonl: 100 of 100 cases, dfbec6d9174c |
| DemoCo | democo.json 7eb046692d7f, now 2027-01-21 05:00 UTC |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | bge-m3:latest 1.24 GB, hermes3:8b 6.0 GB |
| Date | 2026-12-11 |
| Took | 5.5 min |

80 answerable questions and 20 with no answer, all as the first persona.

## Results

| Retriever | Recall@10 | Hit@10 | MRR | Recall@10 English | Recall@10 Arabic |
|---|---|---|---|---|---|
| search | 60.6% | 67.5% | 0.44 | 71.2% | 41.1% |
| dense | 82.5% | 88.8% | 0.79 | 86.5% | 75.0% |
| hybrid | 71.9% | 76.2% | 0.60 | 80.8% | 55.4% |

- **Recall@10**: share of a question's source documents in the top 10 (the Phase 2 gate is ≥ 85%).
- **Hit@10**: at least one source document in the top 10.
- **MRR**: 1 / rank of the first source document.

## No-answer questions and permissions

| Measure | Result |
|---|---|
| Separation of best dense scores (1.0 = one threshold splits them) | 0.88 |
| Best dense score, answerable (median) | 0.640 |
| Best dense score, no answer (median) | 0.535 |
| Documents retrieved that the user can't open | 0 |

## Misses

| Case | Expected | search rank | dense rank | hybrid rank |
|---|---|---|---|---|
| F01-3 | file.proposal.v3, mail.proposal.v3 | – | 33 | – |
| F02-4 | mail.delivery.ask, mail.delivery.ok | – | 2 | – |
| F03-1 | event.grp.terms, mail.grp.summary | – | 1 | – |
| F03-4 | event.grp.terms, mail.grp.summary | – | 1 | – |
| F04-3 | file.budget, mail.budget | – | 4 | – |
| F06-3 | group:project | – | 3 | – |
| F07-2 | mail.vat | – | 1 | – |
| F07-3 | mail.vat | – | 81 | – |
| F10-2 | mail.laptop | – | 1 | – |
| F11-2 | file.leave, mail.leave | – | 1 | – |
| F11-3 | file.leave, mail.leave | – | 1 | – |
| F12-2 | event.townhall | – | 73 | – |
| F16-2 | file.safety, mail.safety | – | 1 | – |
| F17-2 | dm:hamad.alketbi | – | 19 | – |
| F17-3 | dm:hamad.alketbi | – | 16 | – |
| F19-2 | file.project.plan | – | 1 | – |
| F20-2 | mail.invoice | 11 | 21 | 11 |
| F22-3 | file.brochure.ar | 14 | 575 | 26 |
| F24-2 | file.q4.draft | – | 1 | – |
