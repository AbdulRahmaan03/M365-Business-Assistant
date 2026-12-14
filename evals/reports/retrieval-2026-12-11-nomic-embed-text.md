# Retrieval eval: nomic-embed-text

| Run |  |
|---|---|
| Embedding model | nomic-embed-text |
| Dataset | retrieval.jsonl: 100 of 100 cases, dfbec6d9174c |
| DemoCo | democo.json 7eb046692d7f, now 2027-01-21 05:00 UTC |
| Ollama | 0.40.21, context 8192 tokens |
| Model memory | nomic-embed-text:latest 0.39 GB, hermes3:8b 6.0 GB |
| Date | 2026-12-11 |
| Took | 1.6 min |

80 answerable questions and 20 with no answer, all as the first persona.

## Results

| Retriever | Recall@10 | Hit@10 | MRR | Recall@10 English | Recall@10 Arabic |
|---|---|---|---|---|---|
| search | 60.6% | 67.5% | 0.44 | 71.2% | 41.1% |
| dense | 60.0% | 63.7% | 0.54 | 76.9% | 28.6% |
| hybrid | 66.9% | 72.5% | 0.55 | 78.8% | 44.6% |

- **Recall@10**: share of a question's source documents in the top 10 (the Phase 2 gate is ≥ 85%).
- **Hit@10**: at least one source document in the top 10.
- **MRR**: 1 / rank of the first source document.

## No-answer questions and permissions

| Measure | Result |
|---|---|
| Separation of best dense scores (1.0 = one threshold splits them) | 0.67 |
| Best dense score, answerable (median) | 0.734 |
| Best dense score, no answer (median) | 0.701 |
| Documents retrieved that the user can't open | 0 |

## Misses

| Case | Expected | search rank | dense rank | hybrid rank |
|---|---|---|---|---|
| F01-3 | file.proposal.v3, mail.proposal.v3 | – | 262 | – |
| F02-4 | mail.delivery.ask, mail.delivery.ok | – | 541 | – |
| F03-1 | event.grp.terms, mail.grp.summary | – | 11 | – |
| F03-4 | event.grp.terms, mail.grp.summary | – | 318 | – |
| F04-3 | file.budget, mail.budget | – | 197 | – |
| F04-4 | file.budget, mail.budget | 20 | 116 | 12 |
| F06-2 | group:project | 15 | 13 | 11 |
| F06-3 | group:project | – | 622 | – |
| F07-2 | mail.vat | – | 619 | – |
| F07-3 | mail.vat | – | 276 | – |
| F09-2 | mail.falcon.rates | 11 | 145 | 17 |
| F10-2 | mail.laptop | – | 425 | – |
| F11-2 | file.leave, mail.leave | – | 562 | – |
| F11-3 | file.leave, mail.leave | – | 637 | – |
| F12-2 | event.townhall | – | 132 | – |
| F16-2 | file.safety, mail.safety | – | 494 | – |
| F17-2 | dm:hamad.alketbi | – | 547 | – |
| F17-3 | dm:hamad.alketbi | – | 706 | – |
| F19-2 | file.project.plan | – | 681 | – |
| F20-2 | mail.invoice | 11 | 17 | 13 |
| F21-2 | dm:khalid.rahman | 27 | 160 | 28 |
| F24-2 | file.q4.draft | – | 562 | – |
