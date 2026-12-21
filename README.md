# M365 Business Assistant

An AI assistant that lives in Microsoft Teams and works across your Outlook mail, calendar, OneDrive and SharePoint files, Teams chats and To Do tasks. It answers questions with links to its sources, prepares daily and meeting briefings, keeps track of what you promised, and drafts emails, meeting changes and chat messages, which it sends **only after you confirm**.

> **Status: Phase 1, sign-in and the first briefing (December 2026).** Phase 0 is complete:
> - the configuration and the database;
> - a synthetic demo company with a mock Microsoft Graph;
> - the eval harness, and the model bake-off, which chose `ministral-3:8b` for planning and writing and `bge-m3` for search ([report](evals/reports/bakeoff-2026-12.md));
> - an echo bot in the Agents Playground.
>
> Phase 1 so far:
> - sign-in with your Microsoft 365 account on this PC, with the tokens encrypted;
> - the Graph client and its first adapters, and the Microsoft 365 MCP server with five read tools;
> - the agent (LangGraph): "brief me" and mail "find", in English and Arabic, on the demo company and, after IT's security review, on your own Microsoft 365;
> - background jobs: inbox triage every 5 minutes, the briefing prepared from 07:00 (or at the next start), and a nightly purge of expired data;
> - cards for results, the briefing and "Which Ahmed?" questions, with 👍/👎 on every answer;
> - the checks on the real tenant, with results in [04 §11](docs/blueprint/04-microsoft-365-integration.md#11-real-tenant-checks-phase-1-day-1).
> - a red-team session (17 December), after which the briefing removes hidden characters, keeps emails with instructions for AI away from the model, warns about outside senders using a colleague's or the company's name and about replies that go elsewhere, and drops a summary that names a day of the week the email doesn't ([report](evals/reports/red-team-2026-12.md)).
>
> Still open in Phase 1: five working days of on-time briefings (the run started on 21 December), a live check that a different account is refused, and the speed target for "find" in live use. A faster path for clear find requests, built on 21 December, halves the model's time ([report](evals/reports/find-igpu-ministral-3-8b.md)). The design is in [`docs/blueprint`](docs/blueprint/), and the developer commands are in [AGENTS.md](AGENTS.md#commands).

## What the first version does

| Job | Examples |
|---|---|
| **Briefing** | "Prepare me for tomorrow's meetings"; a daily summary at 07:30 |
| **Ask and find, with sources** | "Find the latest proposal from Ahmed"; "What did we agree with the client last week?"; "Summarise the marketing group chat this week" |
| **Draft and send, with your approval** | "Reply to Sarah confirming the revised delivery date"; "Move my 3 pm with the logistics team to Thursday"; "Tell the project group the truck arrives at 4" |
| **Follow-up tracker** | "What did I promise this week?"; "Who hasn't replied to me?" |

Teams channels and meeting minutes from transcripts come in Phase 4, because they need extra admin consent. See [01 · Product](docs/blueprint/01-product.md) for everything that's in, out and parked.

## Principles

- **Your permissions, nothing more.** It signs in as you (delegated access), so it can only see what you can already see in Microsoft 365.
- **Nothing happens without you.** You confirm every send, calendar change and task on a card that shows exactly what will happen. The pilot has no delete function.
- **Company data stays on this PC.** During the pilot, a local model (Ollama) does all AI processing of real company content. Free cloud AI keys are used only with made-up demo data.
- **Sources, always.** Answers link to the emails, files, chats and meetings they came from.

## How it's built (pilot)

Python 3.12 · FastAPI · Teams SDK for Python · LangGraph and LangChain · its own Microsoft 365 MCP server (official MCP Python SDK) · Microsoft Graph · PostgreSQL with pgvector · Ollama · LangSmith (synthetic data only)

It runs on one Windows PC: one Python process, PostgreSQL in Docker and Ollama. Background jobs prepare the briefing and meeting notes in advance, so the slow local model works before you ask, not while you wait.

## Documents

| Document | What's in it |
|---|---|
| [01 · Product](docs/blueprint/01-product.md) | PRD, users, MVP scope, prioritisation matrix, build vs buy, what we're not doing |
| [02 · Architecture](docs/blueprint/02-architecture.md) | Components, diagrams, technology choices, database schema, modules and API |
| [03 · AI design](docs/blueprint/03-ai-design.md) | Orchestration, skills, retrieval (RAG), memory, model routing, evaluation |
| [04 · Microsoft 365 integration](docs/blueprint/04-microsoft-365-integration.md) | Graph API matrix, permissions, licensing, sign-in and authorisation |
| [05 · Security and governance](docs/blueprint/05-security-governance.md) | Threat model, approvals, prompt-injection defences, data handling, audit |
| [06 · Teams experience](docs/blueprint/06-teams-experience.md) | Conversation design and Adaptive Card layouts |
| [07 · Delivery plan](docs/blueprint/07-delivery-plan.md) | Phases, testing, deployment, effort and risks |
| [IT request](docs/it-request.md) | What we ask IT for: app registration, permissions, Teams testing |

## License

MIT. See [LICENSE](LICENSE).
