# Retrieval eval: embeddinggemma:300m

| Run |  |
|---|---|
| Embedding model | embeddinggemma:300m |
| Dataset | retrieval.jsonl: 100 of 100 cases, dfbec6d9174c |
| DemoCo | democo.json 7eb046692d7f, now 2027-01-21 05:00 UTC |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | embeddinggemma:300m 0.69 GB, hermes3:8b 6.0 GB |
| Date | 2026-12-11 |
| Took | 2.2 min |

80 answerable questions and 20 with no answer, all as the first persona.

## Results

| Retriever | Recall@10 | Hit@10 | MRR | Recall@10 English | Recall@10 Arabic |
|---|---|---|---|---|---|
| search | 60.6% | 67.5% | 0.44 | 71.2% | 41.1% |
| dense | 83.8% | 88.8% | 0.82 | 90.4% | 71.4% |
| hybrid | 75.0% | 78.8% | 0.59 | 81.7% | 62.5% |

- **Recall@10**: share of a question's source documents in the top 10 (the Phase 2 gate is ≥ 85%).
- **Hit@10**: at least one source document in the top 10.
- **MRR**: 1 / rank of the first source document.

## No-answer questions and permissions

| Measure | Result |
|---|---|
| Separation of best dense scores (1.0 = one threshold splits them) | 0.83 |
| Best dense score, answerable (median) | 0.538 |
| Best dense score, no answer (median) | 0.389 |
| Documents retrieved that the user can't open | 0 |

## Misses

| Case | Expected | search rank | dense rank | hybrid rank |
|---|---|---|---|---|
| F01-3 | file.proposal.v3, mail.proposal.v3 | – | 8 | – |
| F02-4 | mail.delivery.ask, mail.delivery.ok | – | 1 | – |
| F03-1 | event.grp.terms, mail.grp.summary | – | 1 | – |
| F03-4 | event.grp.terms, mail.grp.summary | – | 1 | – |
| F04-3 | file.budget, mail.budget | – | 1 | – |
| F06-3 | group:project | – | 61 | – |
| F07-2 | mail.vat | – | 1 | – |
| F07-3 | mail.vat | – | 2 | – |
| F10-2 | mail.laptop | – | 1 | – |
| F11-2 | file.leave, mail.leave | – | 1 | – |
| F11-3 | file.leave, mail.leave | – | 1 | – |
| F12-2 | event.townhall | – | 74 | – |
| F16-2 | file.safety, mail.safety | – | 1 | – |
| F17-2 | dm:hamad.alketbi | – | 91 | – |
| F17-3 | dm:hamad.alketbi | – | 190 | – |
| F19-2 | file.project.plan | – | 1 | – |
| F24-2 | file.q4.draft | – | 1 | – |
