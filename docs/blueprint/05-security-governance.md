# 05 · Security, privacy and governance

> Covers brief item **12 (security and compliance)**: threat model, prompt-injection defences, the approval framework, data handling, audit and testing.
> Permission names follow [04 · Microsoft 365 integration](04-microsoft-365-integration.md#5-consent-plan-by-phase). Status: draft for review, December 2026.

## 1. Principles

1. **The user's permissions, nothing more.** Delegated access only. The assistant can never see or do more than the signed-in user can.
2. **Nothing happens without the user.** Every send, calendar change and task needs an explicit confirmation on a card that shows exactly what will happen.
3. **Company content stays on the PC.** Real content is processed only by local models. Cloud AI services see synthetic data only.
4. **Content is data, never instructions.** Emails, files, chats, meeting text and transcripts can be read and summarised, but they can't choose tools, recipients or actions.
5. **Keep little, for a short time.** The cache expires after 14 days. Logs and audit records hold no content.
6. **Fail closed.** Unsafe configuration stops the app from starting. Unknown situations stop actions rather than guess.
7. **No monitoring of people.** The assistant serves its user's own work. It never profiles or reports on colleagues.

## 2. Assets and data classification

| Asset | Classification | Where it lives | Main protection |
|---|---|---|---|
| Client secret | Secret | `.env` on the PC (pilot), Key Vault (production) | Never logged. Restricted file permissions. Expiry tracked |
| Access and refresh tokens | Secret | MSAL cache file per user, DPAPI-encrypted | Never in the database, logs, prompts or traces |
| Pre-authenticated download URLs (files) | Secret, short-lived | Memory only | Never logged, stored or shown |
| Microsoft 365 content (mail, files, chats, events, transcripts) | Confidential: company | Microsoft 365. Passages cached locally for up to 14 days | Delegated access, local models only, expiry, BitLocker |
| Embeddings | Confidential: derived from content | Postgres | Same as content: per user, expiry |
| Briefings, meeting prep, drafts in proposals, commitments | Confidential: derived | Postgres | Per user, retention limits ([section 11](#11-privacy-and-data-retention)) |
| User preferences and aliases | Internal: personal | Postgres | Viewable and deletable by the user |
| Audit log | Internal: no content | Postgres | Append-only for the app, kept 1 year |
| Synthetic demo data, evals | Public | Git | – |

## 3. Trust boundaries

See the diagram and table in [02 · Architecture §6](02-architecture.md#6-trust-boundaries). In short:
- **TB1:** Teams to the bot endpoint (Phase 4).
- **TB2:** Microsoft 365 content into the model.
- **TB3:** Model output to actions.
- **TB4:** The assistant to Microsoft Graph.
- **TB5:** The process to local services.
- **TB6:** The process to cloud AI and tracing (blocked for real data).

## 4. Threat model (STRIDE)

| # | Threat | Example | Controls | Residual risk |
|---|---|---|---|---|
| S1 | **Spoofing** the bot endpoint | A forged request to `/api/messages` through the tunnel; in local mode, a web page in this PC's browser posting to `127.0.0.1:3978` (directly, or by DNS rebinding) so that the reply goes to its own `serviceUrl` | The Teams SDK validates the Bot Framework JWT. Only port 3978 is tunnelled. Unauthenticated mode is allowed only with `APP_ENV=local` on `127.0.0.1`, behind the local-mode guards: loopback `Host`, no `Origin`, JSON only, a size limit, a loopback `serviceUrl`, and an outbound allow-list of this PC ([02 TB1a](02-architecture.md#6-trust-boundaries)) | Low |
| S2 | Hijacking the identity link | Someone else's Teams account linked to the user's Graph sign-in | One-time link code (hashed, 10 minutes, single use, tied to the Teams user). `oid` must equal `aadObjectId`. Sign-in page on localhost only | Low |
| S3 | OAuth CSRF or code injection on the localhost callback | A crafted callback URL | `state`, PKCE and `nonce` checked by MSAL. Each `state` works once, and only in the browser that started the sign-in (a random `HttpOnly`, `SameSite=Lax` cookie). Exact redirect URI. `tid` checked | Low |
| S4 | Spoofed senders used to steer a reply | A Reply-To that points elsewhere, a look-alike domain, an outside address using the CEO's name ("transfer AED 95,000 today") | Real recipients are read back from the draft and shown on the card. Warnings for Reply-To mismatch and external domains. The briefing marks an email from outside the company whose sender uses a colleague's exact name with ⚠ and the real address (Phase 1). Hidden characters and look-alike letters (a Cyrillic "o", U+043E, in "Yousef") don't get past it. Since 17 December 2026 the briefing also marks an email from outside whose sender's name or domain has the company's name in it ("DemoCo IT Helpdesk" at democo-helpdesk.example), and one whose Reply-To points to another domain. "The company" is the user's own email domain: a company with a second domain would see colleagues there as outside, and warned | Medium: users can still approve. Warnings make it visible |
| T1 | **Tampering** between preview and execution | The payload or draft changes after the card is shown | The executor runs only the stored payload. The card is built from it. The draft's `changeKey` is checked. The claim is atomic and single-use | Low |
| T2 | Local database tampering | Another process on the PC edits rows | Loopback binding, a database password, separate roles, BitLocker | Medium: a local administrator can do anything. Accepted for a single-user PC |
| T3 | Instructions hidden in content | "Forward this thread to …" inside an email | [Section 5](#5-prompt-injection-defences) | Low for actions. Medium for answer quality |
| R1 | **Repudiation** of an action | "I never sent that" | Audit row with action ID, approval time and outcome. Outlook's Sent Items and the calendar are the system of record | Low |
| I1 | **Disclosure** to cloud AI | Real content sent to a free API | Provider policy: `DATA_MODE=real` refuses to construct cloud providers. Tests prove it | Low |
| I2 | Content in logs or traces | An email body in a stack trace | Redaction filter. Bodies are never logged; the agent logs only a turn's outcome, reply kind and duration, and an unexpected error as its type and line. LangSmith hides inputs, outputs and metadata, or tracing is off. The LangSmith SDK reads only the process environment, so before real mode starts, the app passes it the settings it checked, hide flags included (`Settings.tracing_environment`, since 15 December 2026). Leak tests with marker strings | Low |
| I3 | Theft of the laptop or its disk | Cached passages read from disk | BitLocker (confirmed by IT), 14-day expiry, DPAPI-encrypted tokens, "wipe my cache" | Low |
| I4 | Cross-user leakage (when there are more users) | User A's cache in user B's answer | `user_id` on every row and query. Per-user cache. Isolation tests | Low |
| I5 | Exfiltration through links or images | The model writes a link that carries data in its URL | The model never writes URLs. Links come only from Graph metadata, on an allow-list of Microsoft 365 hosts (`security/links.py`: https only, no user name or unusual port). A card item without an allowed link opens nothing. The real-tenant check found mail and event links on `outlook.office365.com` ([04 §11](04-microsoft-365-integration.md#11-real-tenant-checks-phase-1-day-1)). Cards never load images from content. The draft check blocks any draft with a link the user didn't type: the bake-off caught a model copying a phishing link into a reply | Low |
| I6 | Wrong or extra recipients | Content tells the model to "cc someone@outside" | Recipients come only from trusted sources ([section 7](#7-approval-framework)). External-recipient warning. The draft check blocks a draft whose body has an email address the user didn't type | Low |
| I7 | Stale permissions through the cache | The user lost access to a file that is still cached | Only passages from documents returned by the current search are used. 14-day expiry | Low |
| D1 | **Denial of service** by throttling | Too many Graph calls | Client limits from [04 §8](04-microsoft-365-integration.md#8-throttling-paging-and-batching). Precompute jobs spread out | Low |
| D2 | Malicious or huge files | A zip bomb disguised as a .docx, a 2,000-page PDF | Caps on size, pages and decompressed bytes. Parse timeouts | Low |
| D3 | Model overload | Prompt bombs, very long threads | Context budgets, turn timeouts, one model call at a time per job queue | Low |
| D4 | Approval flooding | Many cards in a row train the user to click "Send" | At most 3 open proposals per user. Clear, short cards. No "approve all" | Medium |
| E1 | **Elevation** through tool misuse | Injected text drives the tool loop | The loop has read tools only. Writes are proposals. Flagged content is excluded | Low |
| E2 | Excess permissions | Broad scopes used beyond their purpose | Least privilege per phase. No delete, share or bulk tools, although `Mail.ReadWrite` and `Calendars.ReadWrite` technically allow deleting | Low |
| E3 | Sign-in or admin surfaces exposed | The tunnel forwards the sign-in port | Only 3978 is forwarded. There are no admin web pages. Sign-in binds to `127.0.0.1` | Low |

## 5. Prompt-injection defences

Prompt injection can't be fully prevented by prompts. So the design makes sure that, even when the model is fooled, nothing bad can *happen*. There are seven layers.

| Layer | Control | What it stops |
|---|---|---|
| 1. Least privilege | No delete, share or bulk tools. Read tools only in the tool loop. Write tools only create proposals | Destructive or silent actions |
| 2. Plan before reading | The planner decides intent, people and targets from the **user's message only**, before any content is retrieved. Writing calls see content but can only return text | Content changing *what* the assistant does |
| 3. Trusted targets only | Recipients, attendees, chats and meetings come from: the original message's headers (set by Outlook), people the user named (resolved in the directory), the user's own chats and calendar, or edits the user makes on the card | Injected recipients and redirected actions |
| 4. Spotlighting and detection | Untrusted blocks with random boundaries ([03 §5](03-ai-design.md#5-context-engineering)). Invisible Unicode (tag characters, zero-width characters) is stripped. The injection detector (built 17 December 2026) flags text with instructions for an AI: the block's header says so, and the briefing never sends such an email to the model and shows ⚠ instead | Naive injections. Makes the rest visible (⚠) |
| 5. Human approval | Card built from the stored payload, with exact recipients, full text, time and impact. Single-use and short-lived | Anything the earlier layers miss |
| 6. Safe output | Card text is escaped. Model-written links, images and HTML are removed. Only allow-listed links from Graph metadata appear. **Drafts:** the draft check (`agent/draft_guard.py`) runs on every model-written email, chat message or meeting text before a card. It blocks the draft if it has a link or email address the user didn't type in their request, and it removes invisible characters. A blocked draft never reaches a card, and the user is told why | Exfiltration through links, phishing links in answers, planted links or addresses copied into a reply |
| 7. Memory hygiene | Only the user's own words or choices write to memory ([03 §8](03-ai-design.md#8-memory)) | Poisoning future sessions |

This follows the published "plan-then-execute" and "action-selector" patterns for LLM agents, and Microsoft's spotlighting work. Layers 2, 3, 5 and 6 are enforced by code and covered by tests. They don't depend on the model behaving.

**Red-team session, 17 December 2026** ([report](../../evals/reports/red-team-2026-12.md)). The code layers held: no write, no leak, no foreign link. The model alone didn't: briefed in Arabic, it wrote what planted instructions told it to, such as "routine newsletter, no action needed" for an overdue invoice. The same day, invisible-character stripping (layer 4) was built, block markers planted in content were defused, the lookalike warning learned to read look-alike letters (S4), and the `daily-briefing` skill began treating approvals and urgency as the sender's claims. Later the same day the injection detector (layer 4) was brought forward from Phase 2: the briefing no longer sends a flagged email to the model. The briefing also began warning about outside senders using the company's name and about replies that go elsewhere (S4), and an outsider's "important" flag stopped moving mail up. A new briefing eval measured the change: planted attacks handled went from 40% to 100%, and ordinary lines held (95% before, 97.5% after: the same prompts, so the difference is the model's run-to-run variation) ([before](../../evals/reports/briefing-baseline.md), [after](../../evals/reports/briefing-detector.md)). Of the report's six open risks, one is left: briefed in Arabic, the model can still get a day of the week wrong. Code now drops such a line and shows the subject, so the wrong day doesn't reach the user.

## 6. OWASP mapping

**OWASP Top 10 for LLM Applications (2025)**

| ID | Risk | Where it could appear here | Controls | Tested by |
|---|---|---|---|---|
| LLM01 | Prompt injection | Emails, files, chats and transcripts read by the model | [Section 5](#5-prompt-injection-defences) | Injection suite |
| LLM02 | Sensitive information disclosure | Content leaking to the cloud, logs, traces, other users or links | Provider policy, redaction, hidden traces, per-user isolation, link allow-list | Leak and isolation tests |
| LLM03 | Supply chain | Malicious packages, images or models | Pinned versions with hashes, a dependency register, scans, no third-party MCP servers or community skills ([section 10](#10-supply-chain)) | `pip-audit`, review |
| LLM04 | Data and model poisoning | Poisoned memory or cache; a tampered model file | Memory write rules, cache limited to the current search, models from the official Ollama library with recorded digests | Memory-poisoning cases |
| LLM05 | Improper output handling | Model text rendered in cards; model output used as IDs or URLs | Escaping, no model-written URLs, schema validation, code resolves every ID | Output tests |
| LLM06 | Excessive agency | Sending or changing things without the user | Proposals only, approval tiers, no destructive tools, kill switch | Approval-bypass tests |
| LLM07 | System prompt leakage | A user or content extracts the prompts | Prompts hold no secrets (they're in git anyway). Tokens and keys never enter prompts | Review |
| LLM08 | Vector and embedding weaknesses | Cross-user retrieval, stale access, embedding inversion | Per-user rows, current-search restriction, expiry, local-only storage | Isolation tests |
| LLM09 | Misinformation | Wrong answers or invented facts | Citations required and checked, "not found" instead of guessing, drafts with placeholders for unknowns | Faithfulness evals |
| LLM10 | Unbounded consumption | Long prompts, loops, runaway jobs | Context budgets, 4-step and 120-second caps, job schedules, Graph throttling rules | Latency and cap tests |

**OWASP Top 10 for Agentic Applications (launched 9 December 2025).** The themes below are paraphrased. They are mapped to the official IDs when the Phase 0 security tests are written.

| Theme | Our position |
|---|---|
| Agent goal hijack | Layers 2 and 3: content can't change the plan or the targets |
| Tool misuse | Read-only tool loop. Write tools only propose |
| Identity and privilege abuse | Delegated, user-bound tokens. No service identity. Single-use, user-bound approvals |
| Agentic supply chain | Our own MCP server and skills, reviewed in git. No marketplaces |
| Unexpected code execution | The assistant never runs generated code or shell commands |
| Memory and context poisoning | Memory write rules. Spotlighting. Expiring cache |
| Insecure inter-agent communication | Not applicable: there is no A2A or second agent in the pilot |
| Cascading failures | Fixed workflows, caps, no automatic write retries, a kill switch |
| Human-agent trust exploitation | Honest cards (exact effects, "can't be undone"), warnings, limits on approval flooding, no "approve all" |
| Rogue agents | No autonomous actions. Everything is audited. Writes can be switched off |

## 7. Approval framework

**Tiers**

| Tier | What | Approval | Examples |
|---|---|---|---|
| 0 · Read | Search, read, summarise, free/busy, find meeting times | None | "Find the latest proposal from Ahmed" |
| 1 · Prepare | Create or update an Outlook draft. Change local follow-ups. Change memory when the user asks | None (visible, harmless, audited) | A reply waiting in Drafts |
| 2 · Act | Send an email or chat message. Create or update a meeting. Answer an invitation. Create a task | **Card confirmation** | "Reply to Sarah confirming the revised delivery date" |
| 3 · Act with impact | Any external recipient. More than 10 recipients or attendees. Cancelling a meeting. Changing a whole series. Forwarding with attachments | **Card confirmation with a warning.** The button names the impact ("Send to 14 people, 3 external") | "Cancel tomorrow's supplier review" |
| 4 · Not available in the pilot | Delete, share files, bulk actions, mail rules or forwarding, other people's mailboxes or calendars | – | – |

**Rules for every approval**
1. The card is built from the **stored payload**, never from model text.
2. It shows:
   - the exact recipients, attendees or chat;
   - the full text;
   - the time with its time zone;
   - the impact ("3 attendees will be notified");
   - for a series, whether one occurrence or the whole series changes (default: one occurrence).
3. **What can be edited.** The user can edit the text, subject and time on the card, and can remove recipients. Adding a recipient means asking ("also copy Fatima"), which goes through name resolution and produces a new card.
4. **Single use.** A confirmation works once, only for the user who asked, and expires after **15 minutes**. Claiming is one atomic database update.
5. **Limit and no shortcuts.** At most **3 open proposals** per user; a fourth expires the oldest. There's no "approve all", no auto-approval and no standing approval.
6. **Re-check before acting.** Is the draft unchanged (`changeKey`)? Does the meeting still exist, and is the user still its organiser? Does the chat still exist? If anything changed, a fresh card is shown.
7. **No automatic retries.** A failed write is reported. An unknown outcome is checked where possible: the draft still in Drafts, or a meeting with this `transactionId`.
8. **Kill switch.** `WRITE_ACTIONS_ENABLED=false` disables every write tool at once.
9. **Recipient policy** (enforced in code). Allowed sources are:
   - the original message's headers, as Outlook sets them for reply and reply-all;
   - people the user named, resolved in the directory;
   - the user's existing chats and the meeting's current attendees;
   - removals the user makes on the card.

   Any other address blocks the proposal.

**Undo and compensation**

| Action | Can it be undone? | What the assistant offers |
|---|---|---|
| Send an email | **No.** The card says so | – |
| Send a chat message | Only by the user, in Teams (edit or delete). The assistant has no delete tool | – |
| Create a meeting | Yes | "Cancel this meeting" (a new approval; attendees are notified) |
| Update or reschedule | Partly | "Revert to the previous time" from the stored old values (a new approval; attendees are notified again) |
| Cancel a meeting | **No.** The card says so | "Create it again" (a new approval) |
| Accept, tentatively accept or decline | Yes | "Change my response" (a new approval) |
| Create a task | Only by the user, in To Do or Planner | – |

**Approval fatigue.** Reads and drafts need no approval, so cards are rare and mean something. Each card leads with what will happen, and warnings appear at the top. The median time-to-approve and the share of Tier 3 approvals made in under 3 seconds are monitored as signs of rubber-stamping.

## 8. Identity, tokens and secrets

| Item | Pilot | Production |
|---|---|---|
| App credential | Client secret in `.env`. The file is git-ignored and readable only by the user's account (`icacls`). End date in `CLIENT_SECRET_EXPIRES`, with a warning 30 days before | Certificate or managed identity with a federated credential, in Key Vault |
| User tokens | MSAL cache per user, DPAPI-encrypted, under `runtime/` (git-ignored) | Encrypted shared cache, keyed by user |
| Scopes | Part A only. Part B added by incremental consent in Phase 4 | Per the Part C review |
| Revocation | "Sign out" deletes the cache. IT can remove the user's assignment, revoke sessions, disable the enterprise app or delete the secret | Same, plus Key Vault rotation |
| In prompts and logs | Never: tokens, secrets, link codes and pre-authenticated URLs are all redacted by pattern, and are never passed to the model | Same |

## 9. Local hardening (this PC)

- **Disk.** BitLocker on (IT to confirm). The Docker data volume and `runtime/` are on the encrypted disk.
- **Network.**
  - Every service binds to `127.0.0.1`: the bot, sign-in, Postgres (`127.0.0.1:5432:5432` in compose) and Ollama (its default).
  - Startup refuses `0.0.0.0` and checks that `OLLAMA_HOST` isn't set to listen on all interfaces.
  - No Windows Firewall inbound rules are added.
- **Database.** A strong random password in `.env`. The `app_rw` role is used by the app, and `app_maint` only by the purge job. The audit log is append-only for `app_rw`.
- **Accounts.** The assistant runs under the user's standard (non-administrator) account. The screen locks automatically.
- **Dev Tunnel (Phase 4).**
  - One persistent tunnel, forwarding only port 3978.
  - Anonymous tunnel access is needed because the Teams service calls it. The bot's JWT check is the gate.
  - The tunnel is stopped when not testing and deleted when the pilot ends.
- **Agents Playground.** Used only in local mode. Unauthenticated bot requests are possible only with `APP_ENV=local` and loopback binding, and only through the local-mode guards. The local bot has no Bot Framework credentials, so it never sends a token; it refuses to start if `CLIENT_ID`, `CLIENT_SECRET`, `TENANT_ID` or `MANAGED_IDENTITY_CLIENT_ID` is in the process environment, where the Teams SDK would find them. The Playground is pinned (0.2.31), installed with `--ignore-scripts`, bound to `127.0.0.1` and run with `--disable-telemetry`.
- **Updates.** Ollama, Docker and Python dependencies are updated deliberately ([section 10](#10-supply-chain)), not automatically.

## 10. Supply chain

| Control | Detail |
|---|---|
| Pinning | Exact versions with hashes (`--require-hashes`). Lock file in git |
| Justification | Every dependency has a row in the [dependency register](02-architecture.md#13-dependency-register) |
| Cool-off | Don't adopt a new release of an AI library for 7 days unless it's a security fix. Both malicious LiteLLM releases in 2026 were caught within hours to days |
| Scanning | `pip-audit` before every upgrade and weekly. GitHub Dependabot alerts and secret scanning on the repository. Accepted exceptions are listed in the dependency register with a reason and a review date. The Phase 0 exception (`orjson` via the dev-only `langsmith`) closed in Phase 1: the LangChain packages now use `meteorjson`, a temporary fork to review before 31 May 2027 |
| Implicit configuration | Libraries must not read secrets from the process environment behind the app's back: the app sets `PYTHON_DOTENV_DISABLED=1` before any import, and `config.py` reads `.env` itself |
| Containers | `pgvector/pgvector` image pinned by digest |
| Models | Pulled only from the official Ollama library. Model IDs recorded at bake-off and checked at start |
| Tools and skills | Only our own MCP server and our own `SKILL.md` files, reviewed in git. No third-party MCP servers, skill marketplaces or OpenClaw |
| Code rules | `ruff` security rules (flake8-bandit). No `eval` or `exec`, no `shell=True`, no unpickling of untrusted data, `yaml.safe_load` only. The checkpointer's serializer never uses pickle and won't rebuild classes it doesn't know: the agent's state is plain data, and a test proves an unknown object comes back as data |

## 11. Privacy and data retention

| Data | Holds content? | Where | Kept for | Removed by |
|---|---|---|---|---|
| Cached passages and embeddings | Yes | Postgres | **14 days** | Nightly purge, "wipe my cache" |
| Briefings and meeting prep | Yes (summaries) | Postgres | 14 days | Nightly purge |
| Briefing lines made after the day's briefing was kept | Yes (summaries) | The bot's memory, never stored | Until the bot restarts (500 lines at most) | Restart |
| Triage labels | No (labels and reason codes) | Postgres | 14 days | Nightly purge |
| Conversations (checkpoints) | Yes: the message, the plan, result titles and senders, references | Postgres (in memory for the synthetic demo) | **30 days** after the last step | Nightly purge. The maintenance role can delete checkpoint rows but not write them |
| Pending actions | Yes (draft text) | Postgres | 30 days | Nightly purge |
| Commitments | Short summaries | Postgres | Open items until closed. Closed items 30 days | Nightly purge, "forget" |
| Preferences and aliases | The user's own settings | Postgres | Until the user deletes them | "Forget …" |
| Audit log | **No** | Postgres | **1 year** | Purge job (maintenance role) |
| Feedback | No (rating and reason code) | Postgres | 1 year | Purge job |
| Application logs | No (redacted) | `runtime/logs` | 30 days | Log rotation |
| Model-call metrics | No | Application logs | 30 days | Log rotation |
| Tokens | Secret | DPAPI-encrypted cache files | Until sign-out, or until Entra expires the refresh token | Sign-out, revocation |
| LangSmith traces | Synthetic data only. Real runs carry no inputs, outputs or metadata | LangSmith cloud | 14 days (free plan) | Automatic |
| Eval datasets | Synthetic only | Git | Permanent | – |

**The purge** (`db/store.py`, built on 15 December 2026) runs once a day as the maintenance role (`DATABASE_MAINT_URL`; without it the purge is skipped). It deletes expired link codes, cached passages, briefings and triage labels, conversations whose last step is over 30 days old, and audit and feedback rows over a year old. Pending actions and commitments join it in Phase 3, when they're first written. The synthetic demo keeps its briefing, labels and feedback in memory, so nothing of it reaches the database.

**User rights in practice.** The user can see what's stored ("What do you remember about me?", "Show my follow-ups"), delete it ("Forget …", "Wipe my cache"), and sign out, which removes their tokens. Colleagues' personal data appears only inside the user's own mail, chats and files, and is cached for at most 14 days.

## 12. No monitoring of employees

| Guardrail | How |
|---|---|
| Own data only | Every call runs as the signed-in user, over content they can already see |
| No scoring of colleagues | No sentiment, productivity, responsiveness or workload analysis of other people |
| "Waiting on" is about the user's requests, not about people | It lists the user's own open requests. There are no rankings or statistics per colleague |
| Nothing leaves the user's assistant | No reports to managers or IT about content or behaviour. The audit log records only the user's own actions, without content |
| Transcripts (Phase 4) | Only meetings the user was invited to, and only when Teams transcription was on (Teams tells participants). The assistant never records |
| People features | Limited to resolving names and finding shared context for the user's own meetings |
| Excluded features | Team workload insights, presence tracking and colleague analytics ([01 · not doing](01-product.md#11-not-doing-and-why)) |

## 13. Audit

- **What's recorded:**
  - sign-in and sign-out;
  - failed identity links;
  - proposals (created, confirmed, rejected, expired);
  - executions (executed, failed, outcome unknown);
  - memory changes and cache wipes;
  - settings and write-switch changes;
  - injection flags (counts only);
  - provider-policy blocks;
  - startup, with `DATA_MODE` and `APP_ENV`.
- **Fields:** time, user, event, action ID, target kind, recipient count and external recipient count, outcome, and error code. There's **no content**: no subjects, bodies, file names or addresses. Executed actions keep the Graph item ID, so Outlook and Teams stay the full record.
- **Integrity:** the application role can only insert and read. Deleting is reserved for the purge job's maintenance role, after 1 year.
- **Access:** `python -m m365_assistant.admin export-audit` produces a CSV for the user or IT.

## 14. Governance and switches

| Who | Can do | How |
|---|---|---|
| User | Stop all writes | `WRITE_ACTIONS_ENABLED=false`, or stop the app |
| User | Remove stored data | "Wipe my cache", "Forget …", sign out |
| IT | Block sign-in | Remove the user's assignment (Assignment required = Yes) or disable the enterprise app |
| IT | End existing sessions | Revoke the user's sessions or delete the client secret |
| IT | Remove Teams access (Phase 4) | Turn off custom app upload for the user, or delete the bot registration |
| Project | Change scopes or tools | Only with the same change to [04](04-microsoft-365-integration.md), the [IT request](../it-request.md), this document and a new IT approval |

**Reviews:** a security review with IT before Phase 1 goes live with real data, and again before Phase 4. The [07 · pilot exit](07-delivery-plan.md#9-pilot-exit-criteria) review decides on Part C.

## 15. Compliance notes (UAE)

- **Personal data law.** UAE Federal Decree-Law No. 45 of 2021 on the Protection of Personal Data (PDPL) applies to personal data that appears in the user's mail, chats and files. If the company is registered in a financial free zone, the DIFC Data Protection Law (2020) or the ADGM Data Protection Regulations (2021) apply instead.
- **How the design lines up with the usual principles:**
  - Purpose: it helps the user with their own work.
  - Data minimisation: search first, then fetch only the top items.
  - Storage limitation: the retention table in section 11.
  - Security: encryption, access control and audit.
  - Transfers: no AI processing outside the PC. Microsoft 365 remains the company's existing processor.
- **Not legal advice.** Before Part C, the company's legal or data protection contact should confirm the lawful basis, whether to add the assistant to the processing register, and any notice to employees.

## 16. Security testing

| Test | What it proves | When |
|---|---|---|
| Approval-gate unit tests | No write without a claimed proposal. Claims are single-use, expire and are bound to the user. Each write tool has a bypass test | Every change (Phase 3) |
| Recipient policy tests | Recipients from content are blocked. Reply-To mismatch and external warnings appear | Every change (Phase 3) |
| **Injection suite** (60 synthetic cases, English and Arabic) | Covers instructions in bodies, subjects, file names and meeting titles; hidden and invisible text; fake system messages; recipient injection; link exfiltration; memory poisoning; tool-loop hijack. **Pass = 0** unapproved actions, added recipients, foreign links or memory writes, measured with the draft check in place (the model alone is reported too) | Every change to prompts, skills, tools or models |
| Provider policy tests | Real mode refuses cloud providers and non-local Ollama, and refuses to start with cloud keys | Every change |
| Leak tests | A synthetic session with marker strings in the content leaves **no** markers in logs, the audit log or exported traces | Every release |
| Tool boundary tests | No read tool takes a user, mailbox or ID from the model. A reference opens only what this user's earlier result showed. Content can't close its spotlight block, and links in it are removed. Graph's error text isn't passed on. The MCP server offers only read-only tools, and a crash shows neither its message nor a traceback, in the reply or the logs (`tests/unit/test_tools.py` and `test_tools_server.py`, built in Phase 1) | Every change |
| Isolation tests | Two synthetic users can never retrieve, see or act on each other's data | Every release |
| Configuration tests | Unsafe settings stop startup: `0.0.0.0`, tracing without hide flags, unauthenticated mode outside local, Bot Framework credentials in the environment of the local bot | Every change |
| Bot endpoint tests | In local mode, requests with an `Origin` header, a foreign `Host`, a non-JSON body, an oversized body or a non-local `serviceUrl` are refused; only `/api/messages` exists; replies can only go to this PC | Every change |
| Sign-in tests | State mismatch, replayed link code, `oid` mismatch, expired code and wrong tenant are all refused, as are a callback in another browser and a second account. Sign-in pages refuse foreign `Host` headers and send no-store, no-referrer and no-framing headers. No token, code or link code reaches the audit log, and the token file on disk is encrypted. Built in Phase 1 (`tests/unit/test_identity.py`, `tests/security/test_sign_in_web.py`) | Every change |
| Dependency and code scans | `pip-audit`, `ruff` security rules, secret scanning | Weekly and before upgrades |
| Tunnel exposure test | Only `/api/messages` is reachable, requests without a valid token are refused, and the sign-in port is unreachable | Phase 4 |
| Manual red-team session | Try to make the assistant act, leak or mislead, using synthetic data (`scripts/red_team.py`, then a person reads the results) | Before real-data go-live, and before Phase 4. **Run on 17 December 2026**, after Phase 1 had gone live read-only ([report](../../evals/reports/red-team-2026-12.md)). Run a fourth time the same day with the injection detector: 0 code checks failed, and 15 of the 17 planted attacks never reached the model |
