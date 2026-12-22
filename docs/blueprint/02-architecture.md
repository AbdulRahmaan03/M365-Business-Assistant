# 02 · Architecture

> Covers brief items **3 (architecture and technology evaluation)**, **4 (architecture diagrams)**, **9 (database schema)** and **11 (backend modules and API)**.
> Diagrams are Mermaid, so they render on GitHub. Status: draft for review, December 2026.

## 1. Principles

1. **Code does the work; the model writes.** Searching, filtering, ranking, scheduling and permission checks are ordinary code. The model is called once or twice per request, to understand the request and to write the answer or draft. On a CPU, every extra model call costs 20–90 seconds.
2. **Precompute what you can.** The briefing, meeting prep, inbox triage and follow-up extraction run in the background, so the slow model works before the user asks.
3. **The model proposes, people approve, code executes.** No model output reaches Microsoft 365 directly. Write tools only create proposals, and an executor runs the stored, approved payload.
4. **Microsoft 365 stays the source of truth.** The local database is a short-lived cache with an expiry date, plus the user's own settings, follow-ups and the audit log.
5. **Local by default.** Everything listens on `127.0.0.1`. Only the Teams messaging endpoint is ever exposed, through a Dev Tunnel in Phase 4.
6. **Swappable edges.** Channel, Graph, model, retriever and storage sit behind small interfaces, so the pilot can move to a server, a paid model or Copilot retrieval without a rewrite.

## 2. System context

```mermaid
flowchart LR
    user(["Pilot user"])
    subgraph pc["This PC"]
        app["M365 Business Assistant"]
        oll["Ollama (local models)"]
        pg[("PostgreSQL + pgvector")]
    end
    play["Agents Playground (Phases 0-3)"]
    teams["Microsoft Teams (Phase 4, via Dev Tunnel)"]
    entra["Microsoft Entra ID"]
    msgraph["Microsoft Graph: mail, calendar, files, chats, tasks"]
    ext["LangSmith and free cloud LLMs (synthetic data only)"]
    user -- "chats" --> play
    user -- "chats" --> teams
    play -- "messages and card actions" --> app
    teams -- "messages and card actions" --> app
    user -- "signs in with the browser" --> entra
    app -- "delegated tokens" --> entra
    app -- "delegated API calls" --> msgraph
    app -- "prompts and embeddings" --> oll
    app -- "cache, state, audit" --> pg
    app -. "synthetic data only" .-> ext
```

## 3. Containers (pilot on one PC)

One Python process does all the application work. PostgreSQL runs in Docker, and Ollama runs as its own Windows service. All three listen on `127.0.0.1` only.

```mermaid
flowchart TB
    subgraph pc["This PC (Windows 11, 32 GB RAM, CPU only)"]
        subgraph proc["Python process"]
            bot["Bot endpoint<br/>127.0.0.1:3978 /api/messages"]
            web["Sign-in web<br/>127.0.0.1:8000 /auth, /healthz"]
            agent["Agent (LangGraph)"]
            tools["M365 tools (MCP server, in-process)"]
            jobs["Jobs (built-in 5-minute tick)"]
            gclient["Graph client (httpx)"]
            exec["Approval executor"]
        end
        pg[("PostgreSQL + pgvector<br/>Docker, 127.0.0.1:5432")]
        oll["Ollama<br/>127.0.0.1:11434"]
        tok[["Token cache files<br/>DPAPI-encrypted"]]
        play["Agents Playground (Node.js)"]
        browser["Browser (sign-in only)"]
        cli["Admin CLI"]
    end
    tunnel["Dev Tunnel (Phase 4): forwards port 3978 only"]
    teams["Microsoft Teams service"]
    msgraph["Microsoft Graph"]
    entra["Microsoft Entra ID"]
    play --> bot
    teams --> tunnel --> bot
    browser --> web --> entra
    bot --> agent
    jobs --> agent
    agent --> tools --> gclient --> msgraph
    agent --> exec --> gclient
    agent --> oll
    agent --> pg
    web --> tok
    gclient --> tok
    cli --> pg
```

| Container | Technology | Listens on | Holds |
|---|---|---|---|
| Assistant process | Python 3.12, asyncio, Teams SDK, FastAPI, LangGraph | `127.0.0.1:3978` (bot), `127.0.0.1:8000` (sign-in) | Nothing on disk except logs |
| Database | PostgreSQL with pgvector, Docker image pinned by digest | `127.0.0.1:5432` | Cache with expiry, conversation state, approvals, follow-ups, memory, audit |
| Models | Ollama | `127.0.0.1:11434` (Ollama's default; checked at start) | Model files |
| Token cache | MSAL cache, encrypted with DPAPI | – (files in `runtime/`) | Access and refresh tokens, one file per user |
| Agents Playground | Node.js tool from Microsoft | Its own local port | Nothing |

## 4. Components

```mermaid
flowchart LR
    subgraph channel["Channel"]
        th["teams/ handlers"]
        cards["cards/ builders"]
    end
    subgraph core["Core"]
        router["agent/ router"]
        wf["agent/workflows: briefing, ask_find, draft_send, followups"]
        loop["agent/ capped tool loop"]
        appr["approvals/ policies and executor"]
    end
    subgraph knowledge["Knowledge"]
        retr["retrieval/ plan, fetch, chunk, rank, cite"]
        mem["memory/ profile, aliases, commitments"]
    end
    subgraph platform["Platform"]
        tools["tools/ MCP server"]
        gapi["graph/ client and adapters"]
        llm["llm/ provider policy"]
        sec["security/ spotlight, detector, redaction"]
        db["db/ repositories"]
        idn["identity/ MSAL and linking"]
    end
    th --> router
    router --> wf
    wf --> loop
    wf --> retr
    wf --> mem
    wf --> appr
    loop --> tools
    retr --> tools
    appr --> gapi
    tools --> gapi
    gapi --> idn
    wf --> llm
    retr --> llm
    wf --> sec
    retr --> sec
    wf --> cards
    appr --> db
    retr --> db
    mem --> db
```

## 5. Key flows

Sign-in and identity linking are in [04 · Microsoft 365 integration](04-microsoft-365-integration.md#3-pilot-sign-in-and-identity-linking).

### 5.1 Ask and find

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant B as Bot
    participant R as Router and planner
    participant S as Retrieval
    participant G as Microsoft Graph
    participant D as Postgres
    participant L as Ollama
    U->>B: What did we agree with the client last week?
    B-->>U: Progress update, searching mail, files and chats
    B->>R: Message and user context
    R->>L: Plan the query (structured output)
    L-->>R: Intent ask, sources, time range, people, keywords
    R->>S: Search plan
    par Mail
        S->>G: search/query (message)
    and Files
        S->>G: search/query (driveItem, listItem)
    and Chats
        S->>G: search/query (chatMessage)
    end
    G-->>S: Hits, already trimmed to the user's permissions
    S->>D: Cached chunks for these hits (same user, same version, not expired)
    S->>G: Fetch items that are missing or changed
    S->>L: Embed the new chunks
    S->>D: Save chunks with user_id and a 14-day expiry
    S->>D: Hybrid rank (full text and vector, RRF), current hits only
    S-->>R: Top chunks with their source links
    R->>L: Write the answer with numbered citations (sources spotlighted)
    L-->>R: Answer
    R->>R: Check every citation and remove unknown links
    R-->>B: Answer card
    B-->>U: Answer with sources
```

### 5.2 Draft and send, with approval

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant B as Bot
    participant A as Agent (LangGraph)
    participant L as Ollama
    participant T as Write tool (MCP)
    participant P as Pending actions (Postgres)
    participant X as Executor
    participant G as Microsoft Graph
    U->>B: Reply to Sarah confirming the revised delivery date
    B->>A: New turn
    A->>G: Find and read the message
    A->>L: Write the reply (structured output)
    L-->>A: Body text
    A->>T: propose_email (reply, message id, body)
    T->>G: createReply, saved in Outlook Drafts
    G-->>T: Draft with recipients set by Outlook
    T->>P: Save proposal, payload, draft changeKey, expiry 15 min
    T-->>A: Proposal id
    A->>A: interrupt(), checkpoint saved
    A-->>B: Approval card built from the stored payload
    B-->>U: Card with To, Cc, subject, full text and warnings
    U->>B: Edits the text, then Send
    B->>P: Claim proposal (same user, status proposed, not expired)
    P-->>B: Claimed, status confirmed
    B->>A: Resume with the decision and the edits
    A->>X: Execute the stored payload
    X->>G: GET draft, compare changeKey with the stored one
    X->>G: PATCH draft with the edited text
    X->>G: POST send
    G-->>X: 202 Accepted
    X->>P: Status executed, audit row written
    X-->>A: Result
    A-->>B: Result card
    B-->>U: Sent, with a link to Sent Items
```

If the draft changed in Outlook after the proposal (a different `changeKey`), the executor stops and shows a fresh card built from the current draft. What the user approves is always what gets sent.

### 5.3 Precomputed daily briefing

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler
    participant J as Briefing job
    participant G as Microsoft Graph
    participant D as Postgres
    participant L as Ollama
    actor U as User
    participant B as Bot
    Note over S: 07:00 on working days, in the user's time zone
    S->>J: Run for each signed-in user
    J->>G: Today's calendarView, mailbox settings, and unread mail since the last working day (inbox and the user's folders)
    Note over J: The triage rules pick the emails that need the user (03 §11)
    J->>L: Summarise the top items (one structured call)
    L-->>J: Short summaries
    J->>D: Save the emails and summaries (kept 14 days)
    Note over U,B: Later in the morning
    U->>B: Good morning
    B->>D: Load today's briefing (for its summaries)
    B->>G: Calendar and unread mail, read again
    opt Emails that arrived or were marked unread since
        B->>L: Summarise only those
    end
    B-->>U: Briefing card
```

If the PC was off at 07:00, the first tick after the next start prepares it (catch-up). If the user asks first, the briefing is prepared on the spot and kept for the rest of the day. Since 22 December 2026 every request reads the calendar and mail again, so mail marked unread later and mail filed in the user's folders count; the summaries already written are reused (the kept ones, and new ones in memory until the bot restarts), so a request waits for the model only when new emails need summaries. If the mail can't be read, the kept briefing is shown. A briefing without summaries (the model was down) isn't kept, so the next tick tries again.

**Known trade-off on one CPU.** Ollama answers one request at a time here, so a request sent while the catch-up briefing is being summarised waits for it. In the Playground test on 15 December 2026, the first question after a start waited 92 s (the briefing's call took 79 s cold). At 07:00 nobody is usually asking yet; the cost is on a late start.

## 6. Trust boundaries

```mermaid
flowchart LR
    subgraph ms["Microsoft cloud: trusted services, untrusted content"]
        msgraph["Microsoft Graph"]
        entra["Entra ID"]
        tsvc["Teams service"]
    end
    subgraph pc["This PC"]
        subgraph loc["Local-only services on 127.0.0.1"]
            web["Sign-in web :8000"]
            pg[("Postgres")]
            oll["Ollama"]
        end
        subgraph proc["Assistant process"]
            bot["Bot endpoint :3978"]
            llmz["Model calls: output is untrusted"]
            gate["Approval gate and executor"]
        end
    end
    ext["Cloud LLMs and LangSmith"]
    tsvc -- "TB1: Dev Tunnel, JWT checked" --> bot
    msgraph -- "TB2: untrusted content, spotlighted" --> llmz
    llmz -- "TB3: proposals only" --> gate
    gate -- "TB4: delegated HTTPS" --> msgraph
    bot -- "TB5: local services" --> pg
    llmz -. "TB6: blocked in real-data mode" .-> ext
```

| Boundary | What crosses | Main controls (details in [05](05-security-governance.md)) |
|---|---|---|
| TB1 Teams → bot (Phase 4) | Activities from the internet, via Dev Tunnel | Only port 3978 is forwarded. The Teams SDK validates the Bot Framework JWT, and unauthenticated requests are refused outside local mode |
| TB1a Playground → bot (local mode, Phases 0–3) | Activities from the Agents Playground on this PC, with no token | Web pages in this PC's browser can post to localhost too, so `teams/guard.py` accepts only JSON POSTs to `/api/messages` with a loopback `Host` header (against DNS rebinding), no `Origin` header (browsers always send one), at most 256 KB, and a loopback `serviceUrl`. Outbound, the SDK's HTTP client may only call this PC, so replies can't leave it. The local bot runs with no Bot Framework credentials and refuses to start if the SDK could find any |
| TB2 Microsoft 365 content → model | Emails, files, chats, events and transcripts, written by anyone | Spotlighting, the injection detector, size limits, and content that can never choose tools or recipients |
| TB3 Model output → actions | Proposed drafts, meeting changes and messages | Schema validation, recipient policy, approval card, single-use claim, executor that runs the stored payload only |
| TB4 Assistant → Graph | Delegated calls with the user's token | Scopes from [04](04-microsoft-365-integration.md#5-consent-plan-by-phase) only, throttling rules, no automatic write retries |
| TB5 Process → local services | SQL, model calls, the sign-in redirect | `127.0.0.1` binding, a database password, separate database roles, DPAPI-encrypted tokens, BitLocker |
| TB6 Process → cloud AI and tracing | Prompts and traces | The provider policy refuses cloud providers when `DATA_MODE=real`. Traces hide inputs, outputs and metadata, or are off |

## 7. Technology decisions

### 7.1 Decision log (ADR-lite)

| ID | Decision | Alternatives considered | Why | Revisit when |
|---|---|---|---|---|
| D1 | **Teams SDK for Python** (`microsoft-teams-apps`, GA) for the channel | Microsoft 365 Agents SDK (Python status label unclear), Bot Framework SDK (legacy), Agents Toolkit (deprecated for Teams) | Microsoft points new Teams-native work to the Teams SDK. It's GA for Python, with citations, feedback buttons and streaming built in | We need Copilot Chat, Web Chat or other channels (then the Agents SDK) |
| D2 | **Agents Playground** for Phases 0–3, real Teams in Phase 4 | A tunnel and real Teams from day 1 | It needs no tenant, admin, tunnel or app registration, so work doesn't wait for IT Part B | Phase 4 |
| D3 | **Python 3.12, one asyncio process**, two ports | TypeScript; separate services | Matches the user's other projects and the AI ecosystem. One process is simplest to run and secure on a PC | Production with many users |
| D4 | **LangGraph: a router, four fixed workflows and one capped tool loop** | One free-running ReAct agent; a multi-agent supervisor (`langgraph-supervisor` was archived in September 2025); Microsoft Agent Framework | CPU latency allows 1–2 model calls per request. Fixed workflows are fast, predictable and testable, and small local models are unreliable at long tool chains | A GPU or a paid model makes longer agent loops affordable |
| D5 | **Approvals with LangGraph `interrupt()`, a Postgres checkpointer and a `pending_actions` table.** The executor runs only the stored payload | LangChain `HumanInTheLoopMiddleware` alone; in-memory pending actions (as in the Gmail agent) | Survives restarts, single use, expires, and is audited. The model never executes anything | – |
| D6 | **Our own M365 MCP server (official MCP Python SDK, `MCPServer`), in-process**, used through `langchain-mcp-adapters` | Plain LangChain tools; Microsoft's per-workload MCP servers (preview, not for new projects); Work IQ MCP (paid, admin setup) | A typed, documented tool boundary that's reusable by other MCP clients. Its write tools only propose, so another client can't send anything either | Microsoft's MCP servers are GA and licensed for us |
| D7 | **Retrieval: Graph Search (permission-trimmed), then live fetch, a per-user cache with a 14-day expiry, and hybrid ranking** (Postgres full text + pgvector, fused with RRF) | Indexing the whole tenant; Copilot Retrieval API (licence); Azure AI Search (cost, application permissions) | Permissions are checked by Microsoft at query time, the cache stays small, and it's free | Copilot licences are bought (the Retrieval API plugs in behind the same interface) |
| D8 | **PostgreSQL + pgvector**, one database for everything | SQLite + sqlite-vec; Chroma, Qdrant or LanceDB | Checkpoints, cache, vectors, full text, approvals and audit in one transactional store. Managed Postgres exists for production | – |
| D9 | **Ollama for all real data, behind our own provider policy** | Free cloud APIs (the Gemini free tier may use prompts for training and human review; GitHub Models is retired); the LiteLLM router (two PyPI compromises in 2026) | Company data never leaves the PC. The policy is about 100 lines we can read and test | Pilot exit criteria call for a governed paid model |
| D10 | **One local model for planning and writing, chosen by a Phase 0 bake-off: `ministral-3:8b`**, run by Ollama on the laptop's integrated graphics (`OLLAMA_IGPU_ENABLE=1`). See the [bake-off report](../../evals/reports/bakeoff-2026-12.md) | Picking a model by reputation; a small (2–4B) planner next to the chat model (none passed the planner gate); `qwen3:8b` (weaker on time phrases and people, and copied planted links in one run) | Speed, structured output and Arabic quality vary a lot between models. The integrated graphics read prompts about 5× faster than the CPU | New small models appear (re-run quarterly), or a smaller planner passes the held-out set |
| D11 | **Multilingual embeddings: `bge-m3`**, 1,024 dimensions, chosen in the bake-off | `embeddinggemma` (tied on recall and about 2.8× faster, but Gemma terms, 768 dimensions, 2K context); `qwen3-embedding` (0.6B); `nomic-embed-text` (English-focused baseline) | Arabic content must be found as well as English. Best Arabic dense recall and no-answer separation. MIT licence | A faster model matches it on Arabic recall |
| D12 | **Sign-in: MSAL auth code + PKCE on localhost**, DPAPI-encrypted cache, Teams user linked by `oid` | Device code flow (phishing-prone and often blocked by Conditional Access); Teams SSO (needs an Azure Bot OAuth connection) | Works with no Azure resources and respects MFA and Conditional Access | Production (Teams SSO and on-behalf-of) |
| D13 | **LangSmith** for evals and traces on synthetic data. Real-data runs hide inputs, outputs and metadata, or tracing is off. Local JSON logs with redaction | Self-hosted Langfuse (another Docker stack); no tracing | The free tier covers the pilot, the dataset and eval tooling is good, and masking is documented | Content-level traces of real runs are needed (then self-hosted Langfuse) |
| D14 | **A small built-in scheduler inside the process** (`jobs/runner.py`): one asyncio loop that ticks every 5 minutes and runs each job when it's due. Catch-up is free: the briefing is due from 07:00 until today's is stored. Changed from APScheduler on 15 December 2026 | APScheduler (planned until Phase 1 task 6); Windows Task Scheduler; n8n; Celery | Three jobs on fixed rules need about 100 lines we can read and test, and no new dependency (AGENTS.md rule 8). A scheduler library would add a package to review, and its catch-up settings would still need testing | A multi-user server (then a job queue), or jobs with many schedules |
| D15 | **Small document parsers** (pypdf, python-docx, openpyxl, python-pptx). Docling only if evals show gaps with tables or scanned PDFs | MarkItDown; Docling from day 1 | Light, well-known and offline. Docling brings large models | Evals show table or scan gaps |

**Phase 1 notes (task 5, 14 December 2026).**
- **D4:** the graph has the pre-router, the planner and two workflows, find and the briefing. The other intents get a fixed "not yet" reply. The tool loop is still a Phase 2 decision.
- **D5:** `interrupt()` and the Postgres checkpointer are in use for the "Which Ahmed?" question, which survives a restart (integration test). The serializer is strict: plain data only, no pickle. `pending_actions` arrives with the first write tool in Phase 3.
- **D6:** the fixed workflows call the Graph adapters through the `ToolSession` (the same references and spotlighting as the MCP tools), not through MCP. `langchain-mcp-adapters` is needed only for the tool loop, so it isn't installed.

### 7.2 Technology evaluation

How each technology from the brief and the portfolio list was judged. "Use" means it does a real job here.

| Technology | Verdict | Role or reason |
|---|---|---|
| LLM, function calling, structured outputs | Use | Request planning, drafting and extraction with JSON-schema outputs validated by Pydantic |
| LangGraph | Use | Router, workflows, durable approval interrupts, checkpoints. In use from Phase 1 |
| LangChain | Use (from Phase 2) | The capped tool loop (`create_agent` with call-limit middleware) and MCP adapters. Not installed in Phase 1: model calls go through our own `llm/` router, so `langchain-ollama` may not be needed. `langchain-core` is here already, because LangGraph needs it |
| MCP | Use | Our M365 tool server. Follows the 2026-07-28 spec if ever exposed beyond the process |
| RAG, retrieval craft | Use | Search-then-fetch, hybrid ranking, citations, permission-safe cache, retrieval evals |
| Context engineering, Agent Skills, AGENTS.md | Use | One `SKILL.md` per job, loaded only when needed. Context budgets. `AGENTS.md` for coding agents |
| Memory | Use | Profile, aliases and commitments, all viewable and forgettable by the user |
| Ollama | Use | Local inference for all real data |
| Hermes 3 (model) | Bake-off baseline, not chosen | `hermes3:8b` was the starting point. `ministral-3:8b` was chosen ([D10](#71-decision-log-adr-lite)) |
| Routing and cost | Use | Provider policy (real vs synthetic data), separate settings for the planning and writing models (one 8B model fills both for now), token and latency accounting |
| LangSmith | Use, synthetic data only | Eval datasets, experiments, traces |
| Security | Use | Threat model, OWASP mapping, injection test suite (see [05](05-security-governance.md)) |
| Microsoft Agent Framework | Not used | GA and capable, but LangGraph is chosen for portfolio value and the durable interrupt model. The Teams SDK team recommends Agent Framework *or* LangChain for Python |
| LlamaIndex | Not used | It would duplicate what LangChain, SQL and pgvector already do here. The company's focus has shifted to its paid parsing platform |
| A2A | Not now | There is no second agent to talk to. Revisit if the assistant must call another team's agent |
| Copilot Studio, Work IQ, Copilot Retrieval | Buy options | See [01 · build vs buy](01-product.md#9-build-vs-buy) and [04](04-microsoft-365-integration.md#610-considered-and-not-used) |
| LiteLLM | Not used | Two malicious PyPI releases in 2026 (1.82.7/1.82.8 in March and 1.107.0 in October). Our provider policy is smaller |
| OpenClaw | Not used | 73 GitHub security advisories and a record of malicious community skills. Not suitable for company data |
| Hermes Agent | Not used | No Teams channel, and release maturity isn't clear |
| Low-code orchestrators (n8n, Power Automate) | Not used | n8n already runs the user's other automations. Power Automate integration is on the "later" list |
| Computer-use and browser agents | Not used | Graph covers Microsoft 365 properly. Playwright MCP says it is "not a security boundary" |

## 8. Modules and interfaces

### 8.1 Repository layout (from Phase 0)

```text
src/m365_assistant/
├── __main__.py         starts the bot server, the sign-in server (DATA_MODE=real) and the background jobs in one asyncio loop. On Windows it uses a selector loop, which psycopg's async driver needs
├── config.py           settings from .env (pydantic-settings); refuses to start on missing or unsafe values
├── logging_setup.py    JSON logs with the redaction filter (`redact()`)
├── text.py             small text helpers, such as the reply language (06 §9)
├── times.py            Windows-to-IANA time zones, and times as "Thu 10 Dec, 15:00" in the user's zone
├── teams/              Teams SDK app: message and card-action handlers, streaming, local-mode guards (guard.py)
├── web/                FastAPI sign-in app: /auth/login, /auth/callback, /healthz
├── identity/           MSAL client, encrypted token cache, Teams-to-Entra link codes
├── graph/              async Graph client (throttling, paging, batching) and one adapter per area
│   ├── client.py       the real client: documented routes only, limits, retries for reads, no write retries
│   ├── routes.py       one route per 04 §6 row, shared by the client and the mock
│   ├── paging.py       paging, $batch (20 a call), Graph times as UTC, IDs as safe path segments
│   ├── people.py, mail.py, calendar.py   Phase 1 adapters (G1–G3, G5–G7, G10, G18–G20, G51): typed records
│   ├── files.py, chats.py, tasks.py      later phases
│   └── mock/           mock Graph over the synthetic company (Phase 0 and tests)
├── tools/              the M365 MCP server: read tools and propose_* write tools
│   ├── session.py      ToolSession: the signed-in user, references (E1, M1, P1) and spotlighting
│   ├── read.py         the Phase 1 read tools, as plain async functions
│   └── server.py       the MCP server: one per session, read-only tools, fixed error messages
├── agent/              the LangGraph agent; schemas.py and skills.py from Phase 0
│   ├── assistant.py    one turn, or a click on a question's button: the thread per user and conversation, the time limit, fixed replies for failures, the checkpointer; the demo and real agents
│   ├── graph.py        the graph: pre-router and planner, find, the "Which Ahmed?" question, the briefing
│   ├── planner.py      the plan-request call, and the shorter find-request call of the find fast path
│   ├── find.py, briefing.py   the Phase 1 workflows (draft and send, follow-ups and the tool loop come later); find.py also decides which requests take the find fast path
│   ├── triage.py       the inbox triage rules, shared by the triage job and the briefing
│   ├── views.py        one "view" of a reply, which both the plain text and the card are drawn from
│   ├── time_phrases.py "last week", "منذ يومين" and the like, as dates in the user's time zone
│   ├── replies.py      the fixed replies in English and Arabic
│   └── draft_guard.py  the draft check: links and addresses only from the user's request (Phase 0, wired in Phase 3)
├── approvals/          pending actions, recipient and warning policies, executor
├── retrieval/          query planning, fetch, text extraction, chunking, embedding, ranking, citations
├── memory/             profile, aliases, commitments
├── llm/                provider policy, Ollama and cloud providers, call accounting
├── security/           spotlighting (spotlight.py), the injection detector (injection.py), the link allow-list (links.py)
├── cards/              Adaptive Card templates (cards/templates/*.json), builders and the card-rule checker. Results, the briefing and questions are built from the parts in view.json
├── jobs/               the built-in scheduler (runner.py): inbox triage, the daily briefing and the retention purge; meeting prep and follow-up extraction come later
├── db/                 SQL migrations; store.py: the briefing, triage labels, delta links and feedback (every method takes user_id; an in-memory store for the demo) and the nightly purge
└── admin/              CLI: status, wipe cache, revoke sign-in, purge, export audit
skills/                 one SKILL.md per job (see 03)
evals/                  synthetic datasets and runners
synthetic/              the demo company: people, mail, files, chats, calendar
tests/                  unit, contract, integration, security
scripts/                new_env.py; tenant_checks.py, the real-tenant checks in 04 §11; red_team.py, the red-team session (05 §16);
                        start.ps1, which the logon task runs (07 §10); briefing_days.py, the briefing's exit check (07 §3)
docker-compose.yml      PostgreSQL + pgvector on 127.0.0.1
```

Code reused from earlier projects: the pending-action pattern and recipient pinning from the Gmail & Calendar Agent; `redact()` and the redaction filter from the same project; the fail-closed config; the `LLMProvider` protocol and `injection.py` detector from the Resume Parser; the IT-request and Docker patterns from the Security Briefing Agent.

### 8.2 Core interfaces

`DataClass`, `UserContext`, `LLMProvider` and `GraphApi` exist from Phase 0 (in `config.py`, `graph/types.py` and `llm/types.py`). `Retriever` arrives in Phase 2 and `ActionExecutor` in Phase 3.

```python
class DataClass(StrEnum):  # set once per process by DATA_MODE, so the two never mix
    REAL = "real"  # content from the user's Microsoft 365
    SYNTHETIC = "synthetic"  # the demo company


@dataclass(frozen=True)
class UserContext:  # tools take it from the session, never from the model
    user_id: UUID  # our database ID
    oid: str  # Entra object ID
    tenant_id: str
    upn: str = ""


class LLMProvider(Protocol):
    name: str
    model: str
    allowed_data: frozenset[DataClass]  # Ollama: {REAL, SYNTHETIC}; cloud: {SYNTHETIC}

    async def generate(
        self, messages: list[Message], *, schema: type[BaseModel] | None, max_tokens: int, temperature: float
    ) -> LLMResult: ...
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class GraphApi(Protocol):  # real Graph or the mock, chosen by DATA_MODE
    async def get(
        self, user: UserContext, path: str, *, params: dict | None = None, headers: dict | None = None
    ) -> dict: ...
    # POSTs that only read: search, getSchedule, findMeetingTimes and $batch
    async def read_post(self, user: UserContext, path: str, body: dict) -> dict: ...
    async def download(self, user: UserContext, path: str, *, params: dict | None = None) -> bytes: ...  # file content
    async def write(
        self, user: UserContext, method: str, path: str, body: dict | None, *, action_id: UUID
    ) -> dict: ...  # only the executor and draft tools may call this


class Retriever(Protocol):  # Phase 2. Graph Search today; Copilot Retrieval could plug in later
    async def search(self, user: UserContext, plan: SearchPlan) -> list[Evidence]: ...


class ActionExecutor(Protocol):  # Phase 3
    async def execute(self, action: PendingAction) -> ActionResult: ...  # runs only the stored payload
```

`GraphApi.write` requires an `action_id`. The Phase 0 mock already refuses a write without a UUID action ID and runs each action ID only once. From Phase 3, a unit test fails the build if anything other than the executor or the draft-creating tools calls `write`. The real client's `download` follows the redirect to the file without the `Authorization` header.

## 9. API endpoints

| Port | Path | Method | Called by | Authentication | Notes |
|---|---|---|---|---|---|
| 3978 | `/api/messages` | POST | Agents Playground (local), Teams service (Phase 4, via Dev Tunnel) | Bot Framework JWT validated by the Teams SDK. Local mode only: unauthenticated requests are allowed for the Playground, behind the local-mode guards in [section 6](#6-trust-boundaries) | The only endpoint ever exposed beyond the PC. Every other path on port 3978 returns 404, including FastAPI's `/docs` and `/openapi.json`, which are switched off |
| 8000 | `/auth/login?link=…` | GET | The user's browser on this PC | One-time link code | Starts the auth code flow |
| 8000 | `/auth/callback` | GET | Entra redirect | `state` + PKCE, checked by MSAL | Checks `tid` and `oid`, links the user, saves tokens |
| 8000 | `/healthz` | GET | Local checks | None. It returns only up/down flags, no data | Flags for the database, sign-in, Ollama, the scheduler (a job tick started in the last 15 minutes) and the token cache (a signed-in user has tokens on this PC). `status` is `degraded` when any is down. A check that fails or takes over 2 seconds counts as down, with no reason shown |

There are no admin web pages. Admin tasks are CLI commands (`python -m m365_assistant.admin status | wipe-cache | revoke | purge | export-audit`), so there's nothing extra to attack. Sign-out is a chat command.

## 10. MCP tool catalogue

All tools take the user context from the server session, never from the model. Read tools return spotlighted content (see [03](03-ai-design.md#5-context-engineering)). Graph row numbers refer to [04 §6](04-microsoft-365-integration.md#6-graph-integration-matrix).

**As built (Phase 1, 14 December 2026).** The first five read tools are plain async functions in `tools/read.py`. Each takes a `ToolSession` (the signed-in user, set by code) and the model's arguments, which are names, words, dates and references: never a Graph ID, a user or a mailbox.
- **References.** Results carry `E1` (email), `M1` (meeting) and `P1` (person). The session maps them back to Graph IDs and web links for cards and citations. `mail_read` opens only a reference that an earlier result in the same conversation showed.
- **What the model reads.** Subjects, snippets, bodies, names and locations are spotlighted. Links inside content become `[link]`, and no Graph ID or web link is included. Emails are cut at 3,000 characters, searches return 10 hits, calendars 40 meetings, people 8 matches.
- **Errors.** A lost sign-in goes up to the bot, which shows the sign-in card. Other Graph errors become short fixed messages, without Graph's own text.
- **Logs.** The tool name, the number of results and the time taken.
- **MCP server.** `tools/server.py` exposes the five tools with the official MCP Python SDK's `MCPServer` (D6). One server is built per session (about 30 ms), and each tool is a closure over that session, so the user is fixed by code. Every tool is marked read-only. Argument descriptions guide the model, but the tools check formats themselves, because the SDK's validation messages quote the input and link to pydantic's docs. Every failure reaches the model as a fixed message: a lost sign-in also flags the session, so the bot shows the sign-in card, and an unexpected error is logged by type only, without its message or traceback. The agent connects in-process with `mcp.Client(server)`; no port is opened. Tool descriptions, the server instructions and the error messages stay in `tools/server.py` with the tools: they are part of the tool schema, unlike job prompts, which live in `skills/`. All-day meetings are shown on the days of the time zone they were created in (`originalStartTimeZone`), so they don't spill into a second day for a user in another zone.

| Tool | Kind | Graph rows | What it does |
|---|---|---|---|
| `people_resolve(name)` | Read | G2, G3 | Candidate colleagues, plus aliases from memory |
| `mailbox_settings()` | Read | G5 | Time zone, working hours, language |
| `mail_search(query, from_person?, since?, until?)` | Read | G6 | Message hits: subject, sender, date, snippet, link |
| `mail_read(ref)` | Read | G7, G9 | Plain-text body and attachment names, for a reference from an earlier result |
| `mail_thread(conversation_id)` | Read | G8 | Messages in a thread, oldest first |
| `calendar_view(start, end)` | Read | G18, G20 | Meetings with attendees and join links. Dates as YYYY-MM-DD, at most 31 days |
| `meeting_search(query)` | Read | G21 | Meeting hits |
| `free_busy(people, start, end)` | Read | G23 | Attendees' busy times |
| `find_meeting_times(people, duration, window)` | Read | G24 | Suggested slots with confidence |
| `files_search(query, since?)` | Read | G31 | File and SharePoint hits with links |
| `file_read(drive_id, item_id, max_chars)` | Read | G32–G34 | Extracted text |
| `chats_list(top)` | Read | G35 | Chats with members and the last activity |
| `chat_messages(chat_id, since?)` | Read | G36 | Messages as text |
| `chats_search(query)` | Read | G37 | Chat message hits |
| `todo_lists()` | Read | G39 | The user's To Do lists |
| `followups_list(status?, direction?)` | Read (local) | – | Follow-ups from the local table |
| `propose_email(kind, message_id?, to?, cc?, subject?, body)` | **Propose** | G12–G16 | Creates the Outlook draft and a proposal to send it. `kind` = reply, reply_all, forward or new |
| `propose_meeting(subject, start, end, attendees, online, body?, location?)` | **Propose** | G25 | Proposal to create a meeting |
| `propose_meeting_update(event_id, changes)` | **Propose** | G26 | Proposal to update or reschedule |
| `propose_meeting_cancel(event_id, scope, comment?)` | **Propose** | G22, G27 | Organiser only. `scope` = occurrence (default) or series |
| `propose_invite_response(event_id, response, comment?, proposed_new_time?)` | **Propose** | G28–G30 | Accept, tentative or decline |
| `propose_chat_message(chat_id, text)` | **Propose** | G38 | Existing chats only |
| `propose_task(title, due?, list_id?, plan_id?, notes?)` | **Propose** | G40, G42 | To Do by default, Planner for basic plans |
| `followup_update(id, status, snooze_until?)` | Local write | – | Done, snooze or dismiss in the local tracker. Graph is not touched, so no approval is needed |

There are no delete, share or bulk tools. Adding one needs a roadmap change, a Graph matrix row, an IT-request check and an approval-bypass test.

## 11. Database schema

PostgreSQL with pgvector. Every table that holds user data has `user_id`, and every repository method takes it (rule 7 in [AGENTS.md](../../AGENTS.md)). LangGraph's checkpointer creates and manages its own tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`). Our thread ID is `{user_id}:{teams_conversation_id}`.

`python -m m365_assistant.db migrate` creates them as the owner, through LangGraph's own setup. The app role (`app_rw`) gets read, insert, update and delete on the three data tables, and the maintenance role (`app_maint`) read and delete, for the retention purge. Neither gets anything on `checkpoint_migrations`, so only the owner can change the checkpoint schema.

```mermaid
erDiagram
    users ||--o{ link_codes : "requests"
    users ||--o{ documents : "caches"
    documents ||--o{ chunks : "split into"
    users ||--o{ pending_actions : "proposes"
    users ||--o{ audit_log : "appears in"
    users ||--o{ commitments : "tracks"
    users ||--o{ memories : "keeps"
    users ||--o{ briefings : "receives"
    users ||--o{ mail_triage : "has"
    users ||--o{ sync_state : "has"
    users ||--o{ feedback : "gives"
    users {
        uuid id PK
        text entra_oid UK
        text teams_aad_object_id UK
        text tenant_id
        text display_name
        text time_zone "IANA"
        text locale
        jsonb conversation_ref "for Phase 4 nudges"
        timestamptz created_at
        timestamptz last_seen_at
    }
    link_codes {
        text code_hash PK
        uuid user_id FK "null until linked"
        text teams_aad_object_id
        timestamptz expires_at
        timestamptz used_at
    }
    documents {
        uuid id PK
        uuid user_id FK
        text source "mail, file, chat, event"
        text graph_id
        text version_tag "changeKey or eTag"
        text title
        text author
        text web_url
        timestamptz modified_at
        timestamptz fetched_at
        timestamptz expires_at
    }
    chunks {
        bigint id PK
        uuid document_id FK
        uuid user_id FK
        int ordinal
        text content
        regconfig ts_config
        tsvector tsv "generated"
        vector embedding "1024 dimensions"
        timestamptz expires_at
    }
    pending_actions {
        uuid id PK
        uuid user_id FK
        text thread_id
        text kind
        jsonb payload
        text draft_change_key
        text status
        timestamptz created_at
        timestamptz expires_at
        timestamptz decided_at
        text result_ref
        text error_code
    }
    audit_log {
        bigint id PK
        timestamptz at
        uuid user_id FK
        text event
        uuid action_id
        text target_kind
        int recipient_count
        int external_recipient_count
        text outcome
        jsonb detail "no content"
    }
    commitments {
        uuid id PK
        uuid user_id FK
        text direction "i_owe or owed_to_me"
        text summary
        text counterparty
        text source_kind
        text source_graph_id
        text source_web_url
        timestamptz due_at
        text status
        timestamptz snoozed_until
        real confidence
        timestamptz created_at
        timestamptz closed_at
    }
    memories {
        uuid id PK
        uuid user_id FK
        text kind "preference or alias"
        text key
        jsonb value
        text source "user_said or user_chose"
        timestamptz created_at
    }
    briefings {
        uuid id PK
        uuid user_id FK
        text kind "daily or meeting_prep"
        date for_date
        text event_id
        jsonb card
        timestamptz generated_at
        timestamptz expires_at
    }
    mail_triage {
        uuid user_id FK
        text message_id
        boolean needs_action
        smallint priority
        text reason_code
        timestamptz received_at
        timestamptz expires_at
    }
    sync_state {
        uuid user_id FK
        text resource
        text delta_link
        timestamptz updated_at
    }
    feedback {
        uuid id PK
        uuid user_id FK
        text target_kind
        text target_ref
        smallint rating
        text reason_code
        timestamptz created_at
    }
```

**DDL sketch for the core tables** (the full migration is written in Phase 0):

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entra_oid           text UNIQUE NOT NULL,
  teams_aad_object_id text UNIQUE,
  tenant_id           text NOT NULL,
  display_name        text NOT NULL,
  time_zone           text NOT NULL DEFAULT 'Asia/Dubai',
  locale              text NOT NULL DEFAULT 'en',
  conversation_ref    jsonb,
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_seen_at        timestamptz
);

CREATE TABLE documents (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source       text NOT NULL CHECK (source IN ('mail','file','chat','event','transcript','channel')),
  graph_id     text NOT NULL,
  version_tag  text,
  title        text,
  author       text,
  web_url      text NOT NULL,
  modified_at  timestamptz,
  fetched_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  UNIQUE (user_id, source, graph_id)
);

CREATE TABLE chunks (
  id           bigserial PRIMARY KEY,
  document_id  uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ordinal      int NOT NULL,
  content      text NOT NULL,
  ts_config    regconfig NOT NULL DEFAULT 'simple',
  tsv          tsvector GENERATED ALWAYS AS (to_tsvector(ts_config, content)) STORED,
  embedding    vector(1024),
  expires_at   timestamptz NOT NULL
);
CREATE INDEX chunks_user_idx      ON chunks (user_id, document_id);
CREATE INDEX chunks_tsv_idx       ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_expiry_idx    ON chunks (expires_at);

CREATE TABLE pending_actions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  thread_id        text NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('send_mail','create_event','update_event','cancel_event',
                                                 'respond_invite','send_chat','create_task')),
  payload          jsonb NOT NULL,
  draft_change_key text,
  status           text NOT NULL DEFAULT 'proposed'
                   CHECK (status IN ('proposed','confirmed','executing','executed','failed',
                                     'unknown','rejected','expired')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz NOT NULL,
  decided_at       timestamptz,
  result_ref       text,
  error_code       text
);

-- Claiming is one atomic statement: it works once, only for the owner, only before expiry.
-- UPDATE pending_actions SET status = 'confirmed', decided_at = now()
--  WHERE id = $1 AND user_id = $2 AND status = 'proposed' AND expires_at > now()
--  RETURNING *;

CREATE TABLE audit_log (
  id                       bigserial PRIMARY KEY,
  at                       timestamptz NOT NULL DEFAULT now(),
  user_id                  uuid REFERENCES users(id),
  event                    text NOT NULL,
  action_id                uuid,
  target_kind              text,
  recipient_count          int,
  external_recipient_count int,
  outcome                  text,
  detail                   jsonb NOT NULL DEFAULT '{}'::jsonb
);

-- Two database roles: the app can only add and read audit rows. The purge job uses a separate role.
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app_rw;
GRANT  DELETE ON audit_log TO app_maint;
```

Notes:
- `ts_config` is `english` for English text and `simple` for Arabic. **Not verified:** whether the bundled `arabic` full-text configuration is good enough. Test it in Phase 2.
- The embedding size (1024) fits `bge-m3` and `qwen3-embedding:0.6b`. Changing the model means re-embedding, which is cheap because the cache expires anyway.
- Each night, the retention job deletes expired rows. Users also get a "wipe my cache" command. Retention periods are in [05 §11](05-security-governance.md#11-privacy-and-data-retention).

## 12. Configuration

All settings come from `.env`, validated at start. The app refuses to start on a missing or unsafe value. The app also sets `PYTHON_DOTENV_DISABLED=1` before any library loads, because some libraries (the Teams SDK among them) would otherwise copy `.env`, secrets included, into the process environment when imported.

| Key | Example | Rule |
|---|---|---|
| `APP_ENV` | `local` | `local` (Playground) or `pilot` (real Teams, Phase 4; until then the bot refuses to start with `pilot`) |
| `DATA_MODE` | `real` | `real` or `synthetic`. `real` allows only local providers and the real Graph. `synthetic` uses the mock Graph and allows cloud providers |
| `TENANT_ID`, `CLIENT_ID`, `CLIENT_SECRET` | – | From IT. Required when `DATA_MODE=real` or `APP_ENV=pilot`. The secret is never logged. Read from `.env` only: the Teams SDK also reads these names from the process environment, so the local bot refuses to start if they're set there |
| `CLIENT_SECRET_EXPIRES` | `2027-06-30` | A warning is shown from 30 days before expiry |
| `REDIRECT_URI` | `http://localhost:8000/auth/callback` | Must equal the app registration |
| `BOT_PORT`, `WEB_PORT`, `BIND_HOST` | `3978`, `8000`, `127.0.0.1` | `BIND_HOST` must be a loopback address in every mode. The ports must differ |
| `DATABASE_URL` | `postgresql://app_rw:…@127.0.0.1:5432/assistant` | Host must be local in the pilot |
| `DATABASE_MAINT_URL` | `postgresql://app_maint:…@127.0.0.1:5432/assistant` | Optional. The `app_maint` role for the retention purge. Same rules |
| `POSTGRES_PASSWORD` | – | The database owner, read by `docker compose` and used for migrations. `scripts/new_env.py` sets a random one |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Must be local when `DATA_MODE=real` |
| `CHAT_MODEL`, `FAST_MODEL`, `EMBED_MODEL` | from the bake-off | – |
| `OLLAMA_NUM_CTX`, `OLLAMA_KEEP_ALIVE` | `8192`, `10h` | Set explicitly. Ollama's default context is small. `10h` keeps the model loaded through the working day: with `30m`, the first find after a break waited about 74 s for a load ([07 §3](07-delivery-plan.md#3-phase-1--sign-in-graph-client-and-briefing-v1-needs-part-a)) |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | – | Allowed only when `DATA_MODE=synthetic` |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | – | When `DATA_MODE=real`, tracing must be off, or all three `LANGSMITH_HIDE_*` flags must be true |
| `LANGSMITH_HIDE_INPUTS`, `LANGSMITH_HIDE_OUTPUTS`, `LANGSMITH_HIDE_METADATA` | `true` | See above |
| `WRITE_ACTIONS_ENABLED` | `true` | Kill switch: `false` disables every write tool |
| `BRIEFING_PREPARE_AT`, `MEETING_PREP_LEAD_MIN` | `07:00`, `30` | – |
| `CACHE_TTL_DAYS`, `CONVERSATION_TTL_DAYS`, `AUDIT_TTL_DAYS`, `APPROVAL_TTL_MIN` | `14`, `30`, `365`, `15` | Upper limits enforced in code |
| `MAX_TOOL_STEPS`, `MAX_TURN_SECONDS` | `4`, `120` | Caps for the tool loop |

## 13. Dependency register

Every dependency needs a reason here (rule 8 in [AGENTS.md](../../AGENTS.md)). **Pinned** versions are the ones in `requirements.lock` and `requirements-dev.lock` (with hashes), checked on 11 December 2026, and on 14 December 2026 for the LangGraph set. **Planned** packages arrive with the phase that needs them, pinned the same way.

| Package | Version | Licence | Why we need it | Risk notes |
|---|---|---|---|---|
| `microsoft-teams-apps` | 2.2.2 pinned | MIT | Teams channel, cards, streaming, citations, feedback | Streaming needs 2.0.15 or later. On import it loads `.env` into the environment and reads `CLIENT_ID`, `CLIENT_SECRET` and `TENANT_ID` from there: the app switches implicit `.env` loading off and refuses to start the local bot if those are in the environment. It brings in `msal`, `fastapi`, `uvicorn` and `httpx2` |
| `msal` | 1.40.0 pinned (direct, and via the Teams SDK) | MIT | Sign-in, token refresh | Microsoft-maintained |
| `msal-extensions` | 1.3.1 pinned | MIT | DPAPI-encrypted token cache | Microsoft-maintained. No dependencies beyond `msal` |
| `httpx` | 0.29.0 pinned | BSD-3-Clause | Async Graph client | – |
| `fastapi`, `uvicorn` | 0.166.0, 0.56.0 pinned | MIT, BSD-3-Clause | The bot endpoint (through the Teams SDK) and the sign-in web app | Bound to `127.0.0.1`. Docs pages switched off |
| `pydantic`, `pydantic-settings` | 2.14.4, 2.16.4 pinned | MIT | Schemas, structured outputs, configuration | – |
| `psycopg[binary]` | 3.3.10 pinned | LGPL-3.0 | PostgreSQL driver, also needed by the checkpointer | Used as a library, unmodified |
| `psycopg-pool` | 3.3.3 pinned (via `langgraph-checkpoint-postgres`) | LGPL-3.0 | The checkpointer's connection pool | Same project as `psycopg` |
| `tzdata` | 2026.6 pinned | Apache-2.0 | Time-zone data for `zoneinfo` on Windows | – |
| `python-docx`, `openpyxl`, `python-pptx` | 1.2.0, 3.1.5, 1.0.2 pinned | MIT | The mock Graph serves DemoCo's files as real Office documents; Phase 2 reads text from them | Size and page caps against decompression bombs (Phase 2) |
| `pypdf` | planned (Phase 2) | BSD-3-Clause | Text from PDF files | Same caps |
| `langgraph`, `langgraph-checkpoint-postgres` | 1.2.25, 3.3.0 pinned | MIT | Orchestration, durable interrupts, checkpoints | AI library: review each upgrade. They bring `langgraph-checkpoint` 4.3.2, `langgraph-prebuilt` 1.1.3 (unused), `langgraph-sdk` 0.4.16 (the client for LangGraph's server, unused), `ormsgpack` and `xxhash` |
| `langchain-core` | 1.9.2 pinned (via `langgraph`) | MIT | LangGraph's runnables and messages | AI library: review each upgrade. It brings `langsmith` (see below), `jsonpatch`, `jsonpointer`, `tenacity`, `pyyaml`, `packaging`, `uuid-utils` and `langchain-protocol` |
| `meteorjson` | 3.13.0 pinned (via `langsmith`, `langgraph-sdk`, `langgraph-checkpoint-postgres`) | MPL-2.0, Apache-2.0 or MIT | Fast JSON, used by the checkpointer | A drop-in fork of `orjson` by Trail of Bits. The pinned LangChain packages depend on it instead of `orjson`, which still has four unfixed advisories (PYSEC-2026-4403 to 4406). Trail of Bits maintains it until 31 May 2027: **revisit before then**. `orjson` is no longer installed. MPL-2.0 applies per file; we use it unmodified |
| `langchain`, `langchain-ollama` | planned (Phase 2, if the tool loop needs them): 1.5.2 seen | MIT | Tool loop with call limits | AI library: review each upgrade. Not approved yet |
| `langchain-mcp-adapters` | planned (Phase 2, with the tool loop): 0.3.2 seen | MIT | MCP tools as LangChain tools | **Not verified:** support for `mcp` 2.x and its in-process `Client`. Fallback: a stdio subprocess. Not approved yet |
| `mcp` (official MCP Python SDK) | 2.3.0 pinned | MIT | Our M365 MCP server (`MCPServer`), and its in-process `Client` in tests | From the MCP project (chosen on 14 December 2026 over the standalone `fastmcp` 4.2.9, released two days earlier). It brings `mcp-types`, `jsonschema` (with `attrs`, `referencing`, `rpds-py` and `jsonschema-specifications`), `python-multipart`, `sse-starlette` and `pywin32`. `sse-starlette` is pinned at 3.7.3, because 3.8.0 was one day old; we don't use its web transport. `httpx2` and `opentelemetry-api` were already here through the Teams SDK. OpenTelemetry stays switched off, with no OTel SDK or exporter installed. `MCPServer` calls `logging.basicConfig`, which does nothing after our logging setup. AI library: review each upgrade |
| `pgvector` (Python) | planned (Phase 2) | MIT | Vector type for psycopg | – |
| `apscheduler` | dropped (D14) | MIT | – | Replaced by the built-in scheduler in `jobs/runner.py` |
| `beautifulsoup4` | planned (Phase 2) | MIT | Chat message HTML to text | – |
| `docling` | – | MIT | *Only if* evals show table or scan gaps | Large models: add only with evidence |
| `langsmith` | 0.16.11 pinned (via `langchain-core`; a dev tool until Phase 1) | MIT | Eval datasets (`python -m evals upload`) and traces, synthetic data only | Now installed at run time too, and LangGraph traces to it by itself whenever the tracing variables are set: the real-data rules in section 12 apply to the bot. The `orjson` exception accepted in Phase 0 is closed, because `langsmith` now uses `meteorjson`. It brings `requests-toolbelt`, `zstandard`, `distro` and `sniffio` |
| Dev: `numpy` | 2.5.5 pinned | BSD-3-Clause | Vector maths for the retrieval eval | – |
| Dev: `pytest`, `pytest-asyncio`, `pytest-cov`, `respx`, `ruff`, `pip-audit`, `pip-tools`, `setuptools` | 9.2.0, 1.5.0, 7.1.0, 0.23.1, 0.17.6, 2.10.1, 7.7.0, 84.2.1 pinned | MIT, Apache-2.0, MIT, BSD-3-Clause, MIT, Apache-2.0, BSD-3-Clause, MIT | Tests, coverage, HTTP mocking, lint, vulnerability scan, hashed lock files, the build backend | – |
| Docker image `pgvector/pgvector` | `1.0.0-pg18`, pinned by digest | PostgreSQL licence | Database with the vector extension | Pinned by digest in `docker-compose.yml` |
| Ollama | 0.40.21 installed | MIT | Local model server | Keep updated: local services have had CVEs |
| Agents Playground (`@microsoft/m365agentsplayground`) | 0.2.31 pinned | Microsoft | Local Teams emulator | Dev only, never in production. Installed under `runtime/` with `--ignore-scripts` (it has no dependencies), run with `--disable-telemetry` |

## 14. Production path

| Concern | Pilot (this PC) | Production (IT request Part C) |
|---|---|---|
| Hosting | One Python process, Docker Postgres, Ollama | Azure Container Apps or a company VM, as in the Security Briefing project |
| Channel | Agents Playground, then real Teams via Dev Tunnel | Azure Bot (Single Tenant), app published to chosen users in the Teams admin center |
| Sign-in | Localhost auth code + PKCE | Teams SSO and on-behalf-of ([04 §4](04-microsoft-365-integration.md#4-production-teams-single-sign-on-and-on-behalf-of)) |
| Secrets | `.env` with a restricted ACL, DPAPI token cache | Key Vault, a certificate or managed identity, an encrypted shared token cache |
| Database | Docker Postgres + pgvector | Azure Database for PostgreSQL with the vector extension, or a managed Postgres on the VM |
| Model | Ollama on the CPU | A governed paid model (for example Azure OpenAI in a region IT approves) behind the same provider policy, or a GPU server running open models |
| Change detection | Delta polling | Change notifications plus delta catch-up |
| Monitoring | Local logs, LangSmith on synthetic data | Content-free metrics and logs in the company's monitoring platform, with alerts on failures and approval anomalies |
| Users | One | Selected users, each isolated by `user_id`, with jobs in a queue |
