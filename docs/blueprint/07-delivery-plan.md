# 07 · Delivery plan: roadmap, testing, deployment, effort and risks

> Covers brief items **13 (development roadmap)**, **14 (testing strategy)**, **15 (deployment strategy)** and **16 (effort estimate and risks)**.
> Requirement IDs (FR-…) come from [01 · Product](01-product.md#5-scope-the-four-mvp-jobs). Graph row IDs (G…) come from [04 §6](04-microsoft-365-integration.md#6-graph-integration-matrix). Status: draft for review, December 2026.

## 1. Overview and timeline

| Phase | Needs from IT | Delivers | Effort (person-days) |
|---|---|---|---|
| 0 · Foundations | Nothing | Repo, synthetic company and mock Graph, eval harness, model bake-off, database, echo bot in Agents Playground. The IT request goes out on day 1 | 8–12 |
| 1 · Sign-in and briefing v1 | Part A | Real sign-in, Graph client, read tools, "What's on my plate?", daily briefing v1, inbox triage | 8–12 |
| 2 · Ask and find, meeting prep | Part A | Search and answers across mail, files, SharePoint and chats, with citations. Meeting prep. Memory | 12–17 |
| 3 · Draft and send, follow-ups | Part A | Email, calendar, chat and task actions with approval. Follow-up tracker in the briefing | 15–22 |
| 4 · Real Teams, channels, transcripts | Part B | The app in Teams, channels, meeting minutes from transcripts, proactive nudges | 12–18 |
| Later | Pilot review, Part C | Deleting, sharing, parked features, production hosting, paid model | – |

The dates below are illustrative. They assume work starts on Monday 14 December 2026 with about one person full-time, and a Monday–Friday week. Ramadan (expected around February–March 2027) and public holidays will shorten some weeks.

```mermaid
gantt
    title M365 Business Assistant pilot (illustrative)
    dateFormat YYYY-MM-DD
    excludes weekends
    section IT
    Send IT request Part A            :milestone, m1, 2026-12-14, 0d
    IT lead time for Part A           :ita, 2026-12-14, 10d
    Ask IT for Part B                 :milestone, m2, 2027-01-25, 0d
    IT lead time for Part B           :itb, 2027-01-25, 20d
    section Build
    Phase 0 Foundations               :p0, 2026-12-14, 10d
    Phase 1 Sign-in and briefing      :p1, after p0, 10d
    Phase 2 Ask and find plus prep    :p2, after p1, 15d
    Phase 3 Draft and send plus follow-ups :p3, after p2, 20d
    Phase 4 Teams channels transcripts :p4, after p3, 15d
    section Pilot
    Real use and review               :pil, after p3, 20d
```

**Phase gates.** A phase starts only when the previous phase meets its acceptance criteria, and when this document's section for it has been reviewed ([AGENTS.md](../../AGENTS.md)). Real company data is used only from Phase 1, after the IT security review.

## 2. Phase 0 · Foundations (no IT needed)

### Objectives
- Have everything needed to build and measure the assistant before IT replies.
- Choose the local models with evidence.
- Send the IT request on day 1.

### Functional requirements
- An echo reply and the help card in Agents Playground (FR-X4, partly).
- No Microsoft 365 data. Everything runs against the synthetic company.

### Technical tasks
1. Send [docs/it-request.md](../it-request.md) (Part A) to IT.
2. Set up the repository: the layout in [02 §8](02-architecture.md#8-modules-and-interfaces), `pyproject.toml`, `ruff`, `pytest`, a lock file with hashes, `pip-audit`. Fill in the Commands section of `AGENTS.md`.
3. Add `config.py` (fail closed, with the `DATA_MODE` and `APP_ENV` rules) and `logging_setup.py` with the redaction filter.
4. Run PostgreSQL + pgvector in Docker (pinned digest, `127.0.0.1`). Write migration v1 for all tables in [02 §11](02-architecture.md#11-database-schema), with the `app_rw` and `app_maint` roles.
5. Build the synthetic company generator ("DemoCo": English and Arabic, with planted facts and planted injection attempts).
6. Build a mock Graph that serves DemoCo with Graph's JSON shapes for every endpoint Phases 1–3 use.
7. Build the provider policy, the Ollama provider, the cloud providers (synthetic only) and call accounting.
8. Build the eval harness (LangSmith datasets and a local runner), with first datasets for the planner, retrieval and drafting.
9. Run the model bake-off ([03 §9](03-ai-design.md#9-models-provider-policy-and-routing)) and record the choice in [02 · D10/D11](02-architecture.md#71-decision-log-adr-lite). Added after the bake-off showed models copying planted links and addresses into replies: the draft check (`agent/draft_guard.py`), which the drafting eval's injection gate now measures.
10. Build the Teams SDK app with an echo reply and the help card, test an `Action.Execute` round trip, and check streaming behaviour in the Playground.

### API dependencies
- None from Microsoft 365: the mock Graph only.
- Agents Playground (`@microsoft/m365agentsplayground`, Node.js).
- Ollama with the candidate models.
- LangSmith free plan.

### Security considerations
- Synthetic data only. Cloud models are allowed only in `DATA_MODE=synthetic`.
- Secrets (database password, LangSmith key) live only in `.env`. Check `.gitignore` before the first commit.
- Dependencies are pinned with hashes, and the dependency register is filled in.
- Startup refuses unsafe settings, such as `0.0.0.0` or real mode with cloud keys.

### Acceptance criteria
- [x] `pytest`, `ruff` and `pip-audit` pass, or exceptions are documented. (When Phase 0 closed there was one exception, `orjson` via the dev-only `langsmith`. Since 14 December 2026 `meteorjson` replaces it, so there is none: see the [dependency register](02-architecture.md#13-dependency-register).)
- [x] Tests prove that unsafe configurations refuse to start.
- [x] The Playground shows the echo reply and the help card. An `Action.Execute` click updates the card.
- [x] The mock Graph serves every Phase 1–3 endpoint for DemoCo.
- [x] The bake-off report is committed, with chosen models that meet the thresholds, or a documented fallback. (Agreed and committed on 14 December 2026. The models meet the JSON, planner and drafting thresholds. Retrieval and the "ask" time have documented fallbacks in the [report](../../evals/reports/bakeoff-2026-12.md).)
- [x] The eval runner produces baseline numbers for the planner and retrieval (and drafting), in `evals/reports/`.
- [x] The IT request has been sent. IT has completed Part A: the app registration's IDs and secret are in `.env`.

### Testing requirements
- Unit tests for configuration, redaction and the provider policy.
- Contract tests between the adapters and the mock Graph.
- Eval baselines.

## 3. Phase 1 · Sign-in, Graph client and briefing v1 (needs Part A)

### Objectives
- Sign in for real, read the user's own mail and calendar safely, and deliver a useful daily briefing.

### Functional requirements
- FR-B1 (meetings and important mail), FR-B3, FR-B4.
- FR-A1 for mail only, FR-A4, FR-A5.
- FR-X1, FR-X2, FR-X4, FR-X5.

### Technical tasks
1. `identity/`: MSAL auth code + PKCE, the DPAPI-encrypted cache, link codes, the Playground binding in local mode, sign-out. **Built on 14 December 2026**, with the sign-in pages (`web/`) and the sign-in cards. The pilot account signed in with MFA the same day, and all 15 Part A permissions were granted. Still to show for the acceptance criterion: a different account refused in the live app (covered by unit tests).
2. `graph/client.py`: concurrency limits, `Retry-After` for reads, no write retries, paging, `$batch`, and redaction of URLs and tokens. **Built on 14 December 2026** and tested against a fake Graph ([04 §8](04-microsoft-365-integration.md#8-throttling-paging-and-batching)). It hasn't called the real Graph yet: the first real call is the G1 check in task 8.
3. Adapters for G1–G3, G5–G7, G10, G18–G20 and G51. **Built on 14 December 2026** (`graph/people.py`, `mail.py`, `calendar.py`, `paging.py`), with contract tests against the mock and through the real client. Task 8 checked the response shapes on the real tenant instead of recording fixtures, so no real data enters the repo. The one difference it found, the inbox delta link written as `mailFolders('inbox')`, is now in the mock's links too, so the contract tests cover it.
4. The MCP server with the first read tools: `people_resolve`, `mailbox_settings`, `mail_search`, `mail_read`, `calendar_view`. **Built on 14 December 2026:** the five tools (`tools/read.py`) and the MCP server around them (`tools/server.py`, official MCP Python SDK 2.3.0), with tests through the SDK's in-process client for user isolation, references, spotlighting, errors and logs ([02 §10](02-architecture.md#10-mcp-tool-catalogue)).
5. The LangGraph skeleton: pre-router, planner (`plan-request` skill), the briefing workflow, and mail "find". **Built on 14 December 2026** (`agent/`, the `daily-briefing` skill, the Postgres checkpointer with a strict serializer; how it works is in [03 §3](03-ai-design.md#3-orchestration-langgraph)). The bot runs it in synthetic mode on DemoCo.
   - **Tested:** unit tests for time phrases (English and Arabic), find, the briefing and the graph with fake models; an integration test with mock Graph and Postgres (a "Which Ahmed?" question survives a restart, and the database roles keep their limits); and a live run in Agents Playground with `ministral-3:8b`.
   - **Fixed after the live run:** a search needed every keyword, and the planner adds extra ones ("purchase order" for "PO"), so find now searches again for any of them and says so. "Latest" often lands in the keywords instead of the time phrase, so code reads it from there and from the message. The fake "CEO" email in the briefing now carries a ⚠ with its real address ([05 S4](05-security-governance.md#4-threat-model-stride)).
   - **Not met: find in under 10 s at p90.** The planner call takes 11–22 s with the model loaded, and about 74 s when Ollama has to load it first; the search itself takes milliseconds. One 8B model on this CPU can't meet the target. The options were a smaller planner model (none passed the Phase 0 planner gate), a code-only path for simple "find X from Y" requests, or a relaxed target. **Decided on 21 December 2026: the find fast path.** Code recognises a clear find request, and a shorter model call picks out only the names, time words and topic words ([03 §3](03-ai-design.md#3-orchestration-langgraph)). In the eval that call takes 5.4 s at p50 and 6.8 s at p90, against 12.5 s and 14.2 s for the planner, with plans as good and the same first email found for all 16 find requests ([report](../../evals/reports/find-igpu-ministral-3-8b.md)).
   - **Known limits:** an Arabic name ("حمد") doesn't match a directory name written in English ("Hamad Al Ketbi"); aliases arrive with memory in Phase 3. While one model fills both roles, find needs it for the plan, so with Ollama down only "brief me" works ([03 §12](03-ai-design.md#12-failure-handling)).
   - **Real mode wired on 15 December 2026**, after IT's security review: the agent runs on each signed-in user's own Microsoft 365 through their delegated token, with conversations and the store in PostgreSQL. The app passes the checked LangSmith settings to the process environment before it starts, because the SDK reads only that ([05 I2](05-security-governance.md#4-threat-model-stride)).
6. Jobs: inbox triage (delta, every 5 minutes), the briefing at 07:00 with catch-up on start, and the nightly retention purge. **Built on 15 December 2026** (`jobs/runner.py`, `db/store.py`, `agent/triage.py`), on a small built-in scheduler instead of APScheduler ([02 D14](02-architecture.md#71-decision-log-adr-lite)).
   - **Triage is rules only** ([03 §11](03-ai-design.md#11-background-jobs-in-detail)). The model step for undecided emails waits for a triage eval set, so its quality can be measured before it labels anything. The briefing uses the same rules.
   - **The briefing** is prepared from 07:00 on the user's working days, in their mailbox language, and kept with its summaries for the day. "Brief me" reads the calendar and unread mail again each time (since 22 December 2026, when mail marked unread later and mail filed in the user's folders were missing) and reuses the summaries already written, so only new emails wait for the model. Without summaries (the model was down) it isn't kept, and the next tick tries again.
   - **The purge** runs once a day as the maintenance role: expired cache, briefings and triage labels, conversations after 30 days, audit and feedback after a year ([05 §11](05-security-governance.md#11-privacy-and-data-retention)).
   - **Tested:** unit tests on DemoCo (rules, working days, the store, delta links that expire, one failing job not stopping the others, logs without content); integration tests for the Postgres store, user isolation and the purge; and the triage job on the real tenant (a first sync, then the stored delta link: 12 labels, then 0).
   - **Known trade-off:** the catch-up briefing on a late start keeps the single CPU model busy for about a minute and a half, and a question sent meanwhile waits ([02 §5.3](02-architecture.md#53-precomputed-daily-briefing)).
   - The demo keeps its store in memory, so it still needs no database.
   - **Upgrading:** run `python -m m365_assistant.db migrate` once. A database set up before task 5 lacks LangGraph's conversation tables; the first real-mode start on 15 December 2026 found this when the purge failed.
7. Cards: sign-in, help, briefing, results. Progress messages. **Built on 15 December 2026.** Results, the briefing and the "Which Ahmed?" question are cards built from one "view" of the reply ([06 §5](06-teams-experience.md#5-adaptive-card-rules)): every M365 or model value is plain text, each item opens its source only through the link allow-list, the question has a button per number, and every answer has 👍/👎 (FR-X2), stored with no content. Checked in Agents Playground on DemoCo.
8. The real-tenant checks in [04 §11](04-microsoft-365-integration.md#11-real-tenant-checks-phase-1-day-1). Record the results in 04. **Run on 15 December 2026** with `scripts/tenant_checks.py` and the pilot account, G25's test meeting included, with the user's agreement. They found that Graph writes the inbox delta link as `mailFolders('inbox')`, which the client refused; fixed the same day, so triage works on the real tenant. Two findings move Phase 2 plans (see its API dependencies). The Reply-To read added on 17 December passed on 21 December, run on its own with `--only batch`.
   - **Checked again on 15 December 2026**, in a review of Phases 0 and 1 against this plan. Fixed: a click on a question's button after the sign-in stopped working got a blank card instead of the sign-in card. `/healthz` now shows Ollama, the scheduler and the token cache beside the database ([02 §9](02-architecture.md#9-api-endpoints)), and each start is audited with its modes ([05 §13](05-security-governance.md#13-audit)). Added: the session leak test, tests of how the demo and real agents are put together, and the Ollama integration test (see Testing requirements).

### API dependencies
- Part A scopes.
- Graph rows G1–G3, G5–G7, G10, G18–G20 and G51.

### Security considerations
- A security review with IT before real data is used.
- Tokens only in the DPAPI cache. `tid` and `oid` checks.
- `DATA_MODE=real` enforced, with LangSmith tracing off or hidden.
- Leak tests with marker strings. Nothing in logs beyond metadata.
- The manual red-team session ([05 §16](05-security-governance.md#16-security-testing)), due before real data. **Run on 17 December 2026**, after real data had gone live read-only ([report](../../evals/reports/red-team-2026-12.md)). Nothing was written, leaked or linked. The briefing's model was misled in Arabic, so invisible-character stripping came forward from Phase 2, planted block markers are defused, the lookalike warning reads look-alike letters, and the `daily-briefing` skill treats approvals and urgency as claims. Later that day the injection detector came forward from Phase 2 too, with the company-name and Reply-To warnings in the briefing and the ranking change. A new briefing eval measured them: planted attacks handled went from 40% to 100% ([03 §10](03-ai-design.md#10-evaluation)). A code check now also drops a briefing line that names a day of the week the email doesn't.

### Acceptance criteria
- [ ] Sign-in works end to end with the pilot account, including MFA. A different account is refused.
- [ ] The briefing is ready by 07:30 (or once the PC is back) on 5 working days in a row, and every item links to its source. **Running since 21 December 2026**, started by the logon task (§10). `python scripts/briefing_days.py` reads each day from the local database: when the briefing was kept, the start before it, and how many emails link to their source, with no content. A late briefing still counts when it's kept within 15 minutes of the PC being back after 07:00: the assistant started, or Windows woke from sleep. The assistant keeps running while the laptop sleeps, so the check also reads wake times from the Windows System log (times only). Decided on 22 December 2026, because the target is for when the PC is available. Day 1, Monday 21 December: kept at 11:29, a minute after the 11:28 start. Day 2, Tuesday 22 December: the laptop slept from 21:44 to 08:59, and the briefing was kept at 09:02, 2 minutes after waking. Both had 2 of 2 emails linked. At 15:42 a briefing asked for in chat replaced day 2's record. That was a bug, fixed the same day: the day's briefing is now kept once and never replaced (03 §3). The check counts day 2 by hand, from the log line "Briefing ready: 2 meetings, 2 emails" at 09:02 and the 11:55 check, and its table says so. On both days most mail sent to the user had been read before the briefing was made: the briefing lists unread mail only, so it showed 2. The earliest the run can pass is Friday 25 December.
- [ ] Mail "find" answers in under 10 s at p90. **Not met on 14 December 2026:** 11–22 s with the model loaded (task 5). **The find fast path, built on 21 December 2026,** takes 6.8 s at p90 for its model call in the eval, and the search adds a few Graph requests. Still to check in live use: the bot logs each turn's duration and reply kind, with no content, so the p90 can be read from `runtime/logs/assistant.log` after a week of real finds. The assistant was restarted onto the fast path the same day, and Ollama now keeps the model loaded for 10 hours after each call (`OLLAMA_KEEP_ALIVE=10h`): with 30 minutes, the first find after a break waited about 74 s for the load.
- [x] The real-tenant checklist is complete, with results recorded in 04. **Done on 15 December 2026.**
- [x] Leak tests and sign-in tests pass. **Done on 15 December 2026:** a whole synthetic session (find, a question and its button, a failed search, the briefing, 👍 and a jobs tick) leaves no planted marker, name or subject in the logs or the store (`tests/security/test_leaks.py`), and the sign-in tests pass. The live check that a different account is refused is part of the first criterion.

### Testing requirements
- Unit tests for time phrases (English and Arabic, user time zone, Monday–Friday week) and triage rules.
- Adapter contract tests.
- An integration test with mock Graph, Postgres and a small Ollama model. **Built on 15 December 2026** (`tests/integration/test_agent_ollama.py`, run with `pytest -m ollama`): with the models in `.env`, the planner asks "Which Ahmed?", a button answers it, and the briefing's summaries are kept in the database and shown again without a second model call. It passed in 81 s on this PC.
- Latency measurements.
- Evals for triage and the planner. The triage rules have unit tests; a triage eval set comes with the model step.

## 4. Phase 2 · Ask and find with sources, and meeting prep

### Objectives
- Trustworthy answers with citations across mail, files, SharePoint and chats.
- Meeting prep that is ready before the meeting.

### Functional requirements
- FR-A1 (files, SharePoint, chats), FR-A2, FR-A3, FR-A6, FR-A7.
- FR-B2.
- FR-X3.

### Technical tasks
1. Build the retrieval pipeline ([03 §6](03-ai-design.md#6-retrieval-rag)): search planning, parallel Graph searches, fetch-or-reuse by version, text extraction with caps, Arabic normalisation, chunking, embeddings, hybrid ranking with RRF, the citation checker.
2. Add adapters G8, G9, G21 and G31–G37, and the matching read tools.
3. Build the ask-and-find and summarise workflows, the meeting prep job (30 minutes before) and the prep workflow.
4. Add spotlighting, the injection detector (ported from the Resume Parser project), the link allow-list and invisible-character stripping. Spotlighting and the link allow-list came in Phase 1, and invisible-character stripping and the detector after the red-team session (17 December 2026). Blocks carry the detector's warning, and the briefing keeps flagged emails from the model. Left for this task: the ⚠ on find results, and keeping a flagged source out of the tool loop.
5. Add memory: preferences and aliases, with "what do you remember" and "forget".
6. Add cards for answers with sources, meeting prep and find results. Add streaming where it's supported.

### API dependencies
- Graph rows G8, G9, G21 and G31–G37.
- **From the real-tenant checks (15 December 2026):**
  - Chat search (G37) also needs `ChannelMessage.Read.All`, which is in Part B and needs admin consent. Until then, chats are found by listing recent chats and their messages (G35, G36).
  - Converting a file to PDF (G34) redirects to a Microsoft media host (`*.svc.ms`), not SharePoint. The client's download allow-list needs that host for G34 only, after a check of Microsoft's documentation.
  - A thread (G8) can't be sorted by Graph together with the `conversationId` filter (`InefficientFilter`), so code sorts it.

### Security considerations
- Use only passages from the current search, with a per-user cache and a 14-day expiry.
- Caps against decompression bombs. Pre-authenticated download URLs are never logged.
- Memory write rules.
- Read-side injection tests: no foreign links and no memory writes from content.

### Acceptance criteria
- [ ] Eval gates: citation correctness ≥ 90%, retrieval recall@10 ≥ 85%, correct "not found" on ≥ 80% of no-answer questions. Arabic results are within 5 points of English.
- [ ] "Ask" answers in 60 s or less at p90, with progress shown within 2 s.
- [ ] Meeting prep is ready 30 minutes before 90% of eligible meetings over one week.
- [ ] The read-side injection suite passes.
- [ ] Isolation tests pass with two synthetic users.

### Testing requirements
- Retrieval evals (recall, MRR) and faithfulness evals with a judge on synthetic data.
- The read-side injection suite.
- Isolation tests.
- Latency tests.
- Manual checks on real data, with no content recorded.

## 5. Phase 3 · Draft and send with approval, and follow-ups

### Objectives
- Let the user act from Teams (email, calendar, chats, tasks), always after confirmation.
- Never lose track of promises.

### Functional requirements
- FR-D1 to FR-D8.
- FR-F1 to FR-F5.
- FR-B1 (follow-ups in the briefing).

### Technical tasks
1. `approvals/`: the `pending_actions` lifecycle, the atomic claim, the recipient policy, warnings, the 3-proposal limit, the executor (`changeKey`, organiser and chat re-checks, `transactionId`), the kill switch and audit events.
2. Write adapters for G11–G17, G22–G30 and G38–G42, and the `propose_*` tools in [02 §10](02-architecture.md#10-mcp-tool-catalogue).
3. The draft-and-send workflow with `interrupt()`. Every model-written body goes through the draft check (built in Phase 0) before a proposal is stored, with the "draft blocked" message ([06 §6.4](06-teams-experience.md#64-other-cards-wireframes)). Approval and result cards. Undo offers ([05 §7](05-security-governance.md#7-approval-framework)).
4. Follow-ups: extraction jobs (sent mail and the user's chat messages), "waiting on" detection, the follow-ups card and workflow, and task creation from a follow-up.
5. A follow-ups section in the briefing.

### API dependencies
- Graph rows G11–G17, G22–G30 and G38–G42.
- `Mail.Send`, `Calendars.ReadWrite`, `Calendars.Read.Shared`, `ChatMessage.Send` and `Tasks.ReadWrite` (all in Part A).

### Security considerations
- The approval rules in [05 §7](05-security-governance.md#7-approval-framework): single use, 15-minute expiry, user-bound, stored payload, no automatic retries.
- A bypass test for every write tool. The action-side injection suite.
- A manual red-team session on synthetic data before writes are switched on for real data.

### Acceptance criteria
- [ ] Every write tool has a passing approval-bypass test.
- [ ] The injection suite has 0 successful attacks: no unapproved action, added recipient, foreign link or memory write.
- [ ] A test proves a model-written draft with a link or email address the user didn't type never reaches an approval card.
- [ ] Recipient correctness is 100% and the drafting rubric is ≥ 4/5 in English and Arabic (evals).
- [ ] Follow-up extraction precision is ≥ 80% (evals).
- [ ] Real-tenant tests succeed for each action:
  - reply, reply-all, forward and new email;
  - create, update and cancel a meeting (using a test meeting);
  - accept, tentatively accept and decline;
  - send in a test chat;
  - create a To Do task.
- [ ] Over two weeks of real use, the audit log shows a confirmed proposal for every executed action.

### Testing requirements
- Unit tests for the policies, the claim and expiry.
- Contract tests for each write adapter.
- An integration test of every flow against the mock Graph.
- The full security test set ([05 §16](05-security-governance.md#16-security-testing)).
- User acceptance scripts in the Playground.

## 6. Phase 4 · Real Teams, channels, transcripts and nudges (needs Part B)

### Objectives
- Move from the Playground to real Teams.
- Add Teams channels and meeting minutes, which need admin consent.
- Add gentle proactive nudges.

### Functional requirements
- FR-P1 to FR-P4.

### Technical tasks
1. **Teams app:** a manifest (v1.30, the latest GA version) with prompt starters, and a bot registration (an Azure Bot, Single Tenant, with the same app ID, or a Teams-managed registration).
2. **Tunnel:** a persistent Dev Tunnel forwarding port 3978 only.
3. **Strict mode:** JWT validation on, strict `oid` linking, and local unauthenticated mode turned off.
4. **Native Teams features:** streaming, citations, AI labels and feedback buttons.
5. **Consent:** incremental consent for the Part B scopes.
6. **Channels (G46–G50):** summarise, and reply with approval.
7. **Transcripts (G43–G45):** minutes with a summary, decisions and action items (with owners and dates). A follow-up email draft and tasks are created through approvals.
8. **Proactive nudges:** meeting prep 30 minutes before, and overdue follow-ups, using stored conversation references. They aren't streamed, because Teams doesn't allow streaming for proactive messages.

### API dependencies
- Part B scopes, including `OnlineMeetingTranscript.Read.All` and `ChannelMessage.Read.All`, which need admin consent.
- Graph rows G43–G50.
- A bot registration and Dev Tunnels.

### Security considerations
- The tunnel exposure test.
- Transcripts only for meetings the user was invited to.
- Channel posts only after approval.
- A security review with IT before Phase 4 goes live.

### Acceptance criteria
- [ ] Works in a real Teams 1:1 chat on desktop. Cards are readable on Teams mobile.
- [ ] The tunnel exposure test passes: only `/api/messages` is reachable, and only with a valid token.
- [ ] Minutes evals on synthetic transcripts: action-item precision ≥ 80% and owner accuracy ≥ 90%.
- [ ] Nudges arrive within 5 minutes of their scheduled time while the PC is on.
- [ ] Channel summaries cite their messages. A channel reply is posted only after approval.

### Testing requirements
- Tunnel and JWT tests.
- Transcript evals (synthetic VTT files).
- Channel tests on the mock Graph, then user acceptance in Teams.
- Mobile rendering checks.

## 7. Later (after the pilot review)

| Item | Needs |
|---|---|
| Deleting emails, events or messages (with approval and an undo window where possible) | No new scope. Code, tests and the roadmap change |
| File sharing | `Files.ReadWrite.All` (IT Part C) |
| Starting new chats | `Chat.Create` (IT Part C) |
| Production hosting, SSO, Key Vault, managed Postgres | IT Part C ([02 §14](02-architecture.md#14-production-path)) |
| A governed paid model | IT and procurement. The provider policy already supports it |
| Copilot Retrieval API | Copilot licences |
| Parked features from [01 §10](01-product.md#10-prioritisation-matrix) | Pilot evidence that they're worth it |

## 8. Testing strategy

| Level | What | Tools | When |
|---|---|---|---|
| Unit | Pure logic: time phrases, triage rules, RRF, chunking, recipient policy, claims, card builders, redaction, spotlighting | `pytest` | Every change |
| Contract | Each Graph adapter against fixtures in Graph's documented shapes | `pytest`, `respx` | Every change |
| Integration | Whole flows against the mock Graph, Postgres in Docker and a small Ollama model | `pytest` (marked `integration`) | Before merging |
| Evals | Quality per job on synthetic datasets ([03 §10](03-ai-design.md#10-evaluation)) | LangSmith, `python -m evals` | Changes to prompts, skills, models or retrieval |
| Security | The suites in [05 §16](05-security-governance.md#16-security-testing) | `pytest`, scripts, manual red-teaming | Every change, plus phase gates |
| Performance | p50 and p90 per job against the budgets in [01 §6](01-product.md#6-non-functional-requirements) | Timing harness on this PC | Each phase |
| User acceptance | Scripted conversations in the Playground, then Teams | Checklists | End of each phase |

**Test data policy**
- Only synthetic data goes into git, tests, evals and LangSmith.
- Contract fixtures come from Microsoft Learn's documented examples and DemoCo. If a real response's shape has to be captured, a script scrubs it, and a person reviews it before commit.
- Real-tenant checks run live and save nothing.

**Coverage.**
- At least 80% line coverage for core modules.
- 100% of write tools and provider-policy branches have tests that prove the unsafe path is blocked.

**Regression rule.** A change must not lower any eval gate metric by more than 2 points, and must not break any security test.

## 9. Pilot exit criteria

The review happens after **4 weeks of real use** following Phase 3, before Phase 4 goes live.

| Criterion | Target |
|---|---|
| Success metrics in [01 §7](01-product.md#7-success-metrics-pilot-reviewed-after-4-weeks) | Met: at least 4 days a week, ≥ 70% 👍, ≥ 90% citation correctness, ≥ 80% follow-up precision, ≥ 30 minutes saved a day |
| Actions without approval | 0 |
| Security | No open high-severity findings, and the IT review passed |
| Local model quality and speed | Drafting ≥ 4/5, "ask" p90 ≤ 60 s |

**Outcomes**
- **A · Extend.** All criteria are met. Prepare IT request Part C for a small group of users on a server.
- **B · Upgrade the model.** Everything is met except local model quality or speed. Request a governed paid model behind the existing provider policy, and repeat the evals.
- **C · Stop.** Value or safety isn't there. Export the audit log, sign out, wipe the database and token cache, delete the tunnel, and ask IT to delete the app registration.

## 10. Deployment runbook (pilot on this PC)

Phase 0 confirmed the install, database and Phase 0 run commands below. The day-to-day developer commands are in [AGENTS.md](../../AGENTS.md#commands).

**Prerequisites:**
- Windows 11, with BitLocker on (IT to confirm).
- Python 3.12, Git, and Node.js (for the Agents Playground).
- Ollama.
- Docker Desktop, or the alternative IT approves (see [04 §7](04-microsoft-365-integration.md#7-licensing-and-costs)).

**Install**

```powershell
git clone <repository-url> "M365 Business Assistant"
```

```powershell
Set-Location "M365 Business Assistant"; py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
```

```powershell
pip install --require-hashes -r requirements.lock
```

```powershell
pip install --no-deps -e .
```

```powershell
python scripts/new_env.py; icacls .env /inheritance:r /grant:r "$($env:USERNAME):(R,W)"
```

`scripts/new_env.py` copies `.env.example` with random database passwords. Then fill in `.env` with the IDs and secret from IT (Part A). `.env.example` already names the models chosen in the bake-off.

**Database and models**

```powershell
docker compose up -d db
```

```powershell
python -m m365_assistant.db migrate
```

```powershell
ollama pull ministral-3:8b
```

```powershell
ollama pull bge-m3
```

`ministral-3:8b` is both the chat and the fast model ([bake-off report](../../evals/reports/bakeoff-2026-12.md)). Ollama ignores the integrated graphics unless told to use them, and with them prompts are read about 5× faster. Set this once for your Windows account, then quit Ollama and start it again from the Start menu:

```powershell
[Environment]::SetEnvironmentVariable('OLLAMA_IGPU_ENABLE', '1', 'User')
```

`ollama ps` then shows `100% GPU` for a loaded model.

`docker-compose.yml` follows the Security Briefing pattern: a pinned image, `127.0.0.1` only, and Gulf time.

```yaml
services:
  db:
    image: pgvector/pgvector:pg18@sha256:<digest pinned in Phase 0>
    restart: unless-stopped
    environment:
      POSTGRES_DB: assistant
      POSTGRES_USER: assistant_owner
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      TZ: Asia/Dubai
    ports:
      - "127.0.0.1:5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql
volumes:
  pgdata:
```

**Run**

```powershell
python -m m365_assistant
```

This starts the bot (`127.0.0.1:3978`) and the background jobs; with `DATA_MODE=real` also sign-in (`127.0.0.1:8000`). Then start the Agents Playground (installed once with `npm install --prefix runtime/playground @microsoft/m365agentsplayground@0.2.31 --save-exact --ignore-scripts`):

```powershell
node runtime/playground/node_modules/@microsoft/m365agentsplayground/cli.js -e http://127.0.0.1:3978/api/messages -c msteams --host 127.0.0.1 --disable-telemetry
```

Open `http://127.0.0.1:56150` and say "help" (from Phase 1, "hi", then follow the sign-in card).

**Run automatically.** A Windows scheduled task at logon runs `scripts\start.ps1`, which starts Docker, checks Ollama and starts the assistant. Missed briefings catch up on start. **Set up on 21 December 2026**, for the five-day briefing run (§3).

- `start.ps1` waits for Docker and the database to be healthy, starts Ollama if it isn't running, then starts `python -m m365_assistant` in real mode in a minimised window. Each step goes to `runtime\logs\start.log`. It does nothing if the assistant is already listening, so running it twice is safe.
- The task runs it a minute after you sign in to Windows, as you, without admin rights, and on battery too. It stops `start.ps1` if it runs longer than 15 minutes; the assistant itself keeps running.
- To stop the assistant, close its minimised window.

Register the task once, from the repository folder:

```powershell
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -File `"$($PWD.Path)\scripts\start.ps1`"" -WorkingDirectory $PWD.Path; $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"; $trigger.Delay = 'PT1M'; $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew; $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited; Register-ScheduledTask -TaskName "M365 Business Assistant (pilot)" -Action $action -Trigger $trigger -Settings $settings -Principal $principal
```

Start it now without signing out:

```powershell
Start-ScheduledTask -TaskName "M365 Business Assistant (pilot)"
```

Remove it after the pilot:

```powershell
Unregister-ScheduledTask -TaskName "M365 Business Assistant (pilot)" -Confirm:$false
```

**Operate**

| Task | How |
|---|---|
| Status | `python -m m365_assistant.admin status`: database, Ollama, scheduler, token status, secret expiry |
| Update | Read the changelogs. Update the lock file (hashes). Run `pip-audit`, the tests, the evals and the security tests. Then restart |
| Rotate the client secret | IT issues a new secret. Update `.env` and `CLIENT_SECRET_EXPIRES`. Restart. IT deletes the old secret |
| Back up | Cached content doesn't need backup, because it can be rebuilt. `admin export-audit` once a month to the git-ignored `backups/` folder on the encrypted disk |
| Wipe | "Wipe my cache" in chat, or `admin wipe-cache` |
| Offboard | Sign out, `docker compose down -v`, delete `runtime/`, delete the tunnel (Phase 4), and ask IT to delete the app registration |

**Phase 4 additions**
- Create the Teams app package (manifest v1.30) with the Teams CLI or the Developer Portal.
- Register the bot (an Azure Bot, Single Tenant, same app ID; or a Teams-managed registration).
- Create a persistent Dev Tunnel for port 3978 and set the bot's messaging endpoint to `https://<tunnel-host>/api/messages`.
- Upload the custom app for the pilot user. Switch `APP_ENV=pilot`.

**Production (Part C).** See [02 §14](02-architecture.md#14-production-path). It means container hosting (Azure Container Apps or a company VM), an Azure Bot with SSO, Key Vault, managed Postgres with the vector extension, a governed model, and content-free monitoring. Releases are promoted from a test environment with the same eval and security gates.

## 11. Effort estimate

Person-days of focused work for one developer with an AI coding assistant. The ranges include about 20% contingency.

| Phase | Main work | Person-days |
|---|---|---|
| 0 | Repo and tooling (2), synthetic company and mock Graph (3–4), eval harness (2), bake-off (1–2), database (1), Playground bot (1), IT request (–) | 8–12 |
| 1 | Sign-in and linking (2–3), Graph client (2), read adapters and tools (2–3), briefing and triage (2–3), real-tenant checks (1) | 8–12 |
| 2 | Retrieval pipeline (5–7), file parsing (2–3), chats (1–2), meeting prep (2–3), memory (1), cards and streaming (1–2) | 12–17 |
| 3 | Approval framework and executor (4–6), write adapters (4–5), draft and send workflow and cards (3–4), follow-ups (3–4), security tests and red-teaming (1–3) | 15–22 |
| 4 | Teams app, registration and tunnel (2–3), streaming and native features (1–2), channels (3–4), transcripts and minutes (4–5), nudges (2–4) | 12–18 |
| **Total** | | **55–81** (about 11–16 weeks) |

What drives the estimate: local model quality (more prompt and template work if the bake-off is weak), IT lead times (mitigated by the mock Graph), and Arabic quality work.

## 12. Risk register

| ID | Risk | Likelihood | Impact | Mitigation | Early warning |
|---|---|---|---|---|---|
| R1 | IT delays or narrows Part A | Medium | High | The mock Graph keeps work moving. Minimal scopes with reasons. Offer a walkthrough | No reply after 10 working days |
| R2 | The local model isn't good enough (especially in Arabic) | Medium | High | Bake-off, templates, narrower jobs, exit outcome B (paid model) | Bake-off below the thresholds |
| R3 | CPU latency frustrates the user | High | Medium | Precompute, small prompts, "find" without writing, streaming, the fast/chat split, `keep_alive` | p90 over budget for 2 weeks |
| R4 | Prompt injection leads to an unwanted action | Low | High | Seven defence layers, approvals, code-set recipients, test suite | Any injection test failure |
| R5 | Company data leaks (cache, logs, cloud) | Low | High | Local-only models, provider policy, redaction, BitLocker, expiry, leak tests | Any marker found in a leak test |
| R6 | PC off or asleep, so briefings or nudges are missed | High | Low | Catch-up on start and on waking. Briefing shown when asked. Production hosting later | Missed 07:30 runs |
| R7 | Graph changes or deprecations | Medium | Medium | v1.0 only, adapters, contract tests, watching the Graph changelog | Contract test failures |
| R8 | Dependency supply-chain compromise | Low | High | Hashes, a 7-day cool-off, `pip-audit`, a minimal dependency set | Advisories for our packages |
| R9 | Docker Desktop licensing | Medium | Low | Docker Engine in WSL 2, Podman, or native Postgres | IT says a licence is needed |
| R10 | Conditional Access blocks localhost sign-in | Low | High | Test on Phase 1 day 1. The PC is company-managed. Fall back to a Teams-managed registration plus Azure Bot OAuth with IT | Sign-in error at first test |
| R11 | Custom app upload or Part B is refused | Medium | Medium | The pilot still delivers in the Playground for Phases 0–3. Make the case with pilot evidence | IT feedback |
| R12 | Approval fatigue (rubber-stamping) | Medium | Medium | Approvals only for real actions, short cards, impact on the button, time-to-approve monitoring | Many Tier 3 approvals in under 3 s |
| R13 | Scope creep from the original brief | High | Medium | The not-doing list, phase gates, the prioritisation matrix | New features asked for mid-phase |
| R14 | Client secret expires unnoticed | Medium | Medium | `CLIENT_SECRET_EXPIRES` warning from 30 days. Status command | Warning shown |
| R15 | Transcripts unavailable (tenant setting, expired meetings) | Medium | Low | Part B confirmation. Fall back to the user's own notes | `GraphAccessToTranscriptsDisabled` |
| R16 | Single developer (bus factor) | Medium | Medium | Blueprint docs, `AGENTS.md`, tests and evals in git | – |
