# 01 · Product: requirements and priorities

> Covers brief items **1 (PRD)** and **2 (feature prioritisation matrix)**, plus build vs buy and a not-doing list.
> Status: draft for review, December 2026.

## 1. Summary

The M365 Business Assistant is an AI assistant in Microsoft Teams. It works on the signed-in employee's own Microsoft 365 data: Outlook mail, calendar, OneDrive and SharePoint files, Teams chats and To Do tasks. It does four jobs well:

1. It **briefs** you on your day and your meetings.
2. It **finds and answers**, with links to its sources.
3. It **drafts and sends** emails, meeting changes and chat messages, but only after you confirm.
4. It **tracks follow-ups**: what you promised, and what others owe you.

The first version is a pilot for one user on one PC. All AI processing of company data runs on a local model, so company content never goes to an external AI service. The same design scales to more users later on a server.

## 2. Problem

Office work in Microsoft 365 is spread across Outlook, Teams, OneDrive, SharePoint and the calendar. Every day, people lose time to:

- **hunting** for the latest file, the email with the agreed price, or what was said in a chat;
- **preparing** for meetings: who's coming, what we last discussed, which documents matter;
- **remembering promises**, and noticing who hasn't replied;
- **writing routine replies** and juggling meeting times.

Microsoft 365 Copilot addresses some of this, but it needs a paid licence per user (see [section 9](#9-build-vs-buy)). It also doesn't follow our own approval rules or track follow-ups the way we want.

## 3. Goals and non-goals

**Pilot goals**

| # | Goal | Measured by |
|---|---|---|
| G1 | Save the pilot user real time every day | Self-reported time saved, at least 30 minutes a day after 4 weeks of use |
| G2 | Answers you can trust | At least 90% of answers in the eval set cite the correct source, and no invented facts in spot checks |
| G3 | Never act without permission | Zero actions executed without a confirmation, proved by tests and the audit log |
| G4 | A design IT can approve for wider use | IT accepts the security and data-handling design (doc 05) |
| G5 | Portfolio-quality engineering | Evals, tests, threat model and docs published, using synthetic data only |

**Non-goals (pilot)**
- Replacing Microsoft 365 Copilot or matching its breadth.
- Acting on its own. Every change is proposed, then confirmed by a person.
- Looking at other people's data or behaviour (no monitoring, no team analytics).
- Tenant-wide indexing, application permissions, or serving several companies.

## 4. Users

| Persona | Who | What they need most |
|---|---|---|
| **Pilot user** (primary) | The requester. An office employee who lives in Outlook and Teams, works in English and Arabic, has many internal and external contacts, and runs a busy calendar | Morning briefing, fast "find that thing", quick replies, not dropping promises |
| **Manager** (later) | Many meetings, many approvals | Meeting prep, follow-ups, short summaries of long threads |
| **Coordinator** (later) | Lots of external email and group chats (suppliers, customers, logistics) | Drafting replies, tracking who owes what, scheduling |
| **IT administrator** (stakeholder) | Approves and governs the app | Least privilege, audit trail, clear data handling, easy off-switch |

## 5. Scope: the four MVP jobs

### Job 1: Briefing

| ID | Requirement | Phase |
|---|---|---|
| FR-B1 | A daily briefing, prepared before 07:30 on working days (Mon–Fri, user's time zone). It covers today's meetings and conflicts, important unread mail, follow-ups due, and items waiting on others | 1 (meetings, mail), 3 (follow-ups) |
| FR-B2 | Meeting prep on request ("prepare me for tomorrow's meetings") and automatically 30 minutes before each meeting. It covers attendees, the last emails and chats with them, related files, and open commitments | 2 |
| FR-B3 | Every item links to its source (email, event, file or chat) | 1 |
| FR-B4 | It respects the user's time zone and working hours from mailbox settings | 1 |

### Job 2: Ask and find, with sources

| ID | Requirement | Phase |
|---|---|---|
| FR-A1 | Natural-language search across mail, OneDrive and SharePoint files, and 1:1 and group chats: "Find the latest proposal from Ahmed" | 2 (mail search from phase 1) |
| FR-A2 | Answers questions using the content it finds: "What did we agree with the client last week?" | 2 |
| FR-A3 | Every answer cites its sources as numbered links. If nothing relevant is found, it says so instead of guessing | 2 |
| FR-A4 | It resolves people's names to the right colleague, and asks when the name is ambiguous ("Which Ahmed?") | 1 |
| FR-A5 | It understands time phrases ("last week", "since Monday") in the user's time zone | 1 |
| FR-A6 | It summarises a thread, chat or document on request | 2 |
| FR-A7 | It handles English and Arabic questions and content, and replies in the user's language | 2 |

### Job 3: Draft and send, with approval

| ID | Requirement | Phase |
|---|---|---|
| FR-D1 | **Email:** draft a reply, reply-all, new email or forward. The draft is saved in Outlook's Drafts folder automatically, and it is sent only after confirmation | 3 |
| FR-D2 | **Calendar:** find times that suit attendees; create a meeting with a Teams link; update or reschedule; cancel a meeting the user organises (attendees are notified); accept, tentatively accept or decline invitations (optionally proposing a new time). Each needs confirmation | 3 |
| FR-D3 | **Teams chats:** draft and send a message in an existing 1:1 or group chat, after confirmation | 3 |
| FR-D4 | **Tasks:** create a To Do task (or a Planner task in a basic plan), after confirmation | 3 |
| FR-D5 | **Confirmation cards** show exactly what will happen (recipients, attendees, chat, full text, time) and can be edited before confirming | 3 |
| FR-D6 | Confirmations work once, belong to the user who asked, and expire after 15 minutes | 3 |
| FR-D7 | Warnings appear for external recipients, a Reply-To that doesn't match the sender, and cancellations that notify many people | 3 |
| FR-D8 | After acting, it confirms what happened and links to the result (the sent item, the event or the chat) | 3 |

### Job 4: Follow-up tracker

| ID | Requirement | Phase |
|---|---|---|
| FR-F1 | It finds the user's own commitments in their sent mail and chat messages ("I'll send the price list by Thursday") | 3 |
| FR-F2 | It tracks requests the user made that are still unanswered ("waiting on") | 3 |
| FR-F3 | It lists, completes, snoozes or dismisses follow-ups through conversation | 3 |
| FR-F4 | Due and overdue follow-ups appear in the daily briefing | 3 |
| FR-F5 | It offers to turn a follow-up into a To Do task (with confirmation) | 3 |

### Cross-cutting

| ID | Requirement | Phase |
|---|---|---|
| FR-X1 | Asks a clarifying question when a request is ambiguous, instead of guessing | 1 |
| FR-X2 | 👍/👎 feedback on every answer and card | 1 |
| FR-X3 | "What do you remember about me?" and "Forget …" for stored preferences and aliases | 2 |
| FR-X4 | Sign in, sign out, and a help card listing what it can do | 1 |
| FR-X5 | Shows progress while working ("Searching your mail…") | 1 |

### Phase 4 (needs IT Part B)

| ID | Requirement |
|---|---|
| FR-P1 | Works inside real Microsoft Teams (custom app), not only the local Agents Playground |
| FR-P2 | Teams channels: read, summarise, and reply after confirmation |
| FR-P3 | Meeting minutes from transcripts: summary, decisions, action items with owners and dates, a draft follow-up email, and tasks after confirmation |
| FR-P4 | Proactive nudges: a meeting-prep message before meetings, and reminders for overdue follow-ups |

## 6. Non-functional requirements

| Area | Requirement |
|---|---|
| **Privacy** | Real company content is processed only by local models (Ollama on the PC). Cloud AI keys are used only with synthetic data. Traces of real-data runs contain no content |
| **Security** | Delegated permissions only. Least privilege. Every write needs confirmation. No delete, share or bulk actions in the pilot. See [05 · Security](05-security-governance.md) |
| **Speed** (on this PC: CPU only, 32 GB RAM) | First progress message within 2 s. "Find" answers (search only) within 10 s. Answers that need reading and writing within 60 s at p90, streamed. Meeting prep is precomputed, so it appears instantly. The briefing reads the calendar and mail again each time (a few seconds) and reuses the summaries already written, so only new emails wait for the model |
| **Availability** | Works while the PC is on and signed in. If it was off, the briefing runs on the next start. Clear messages when Microsoft 365 or the model is unavailable |
| **Languages** | English and Arabic, with right-to-left layout in cards where needed |
| **Time** | Gulf Standard Time by default, and always the user's mailbox time zone and working hours. Working week Monday–Friday |
| **Data retention** | Cached content 14 days, conversations 30 days, audit log 1 year (no content). See doc 05 |
| **Maintainability** | Modular, typed Python. Each Graph capability is behind an interface. Evals and tests for every job |
| **Portability** | The same code runs on a company VM or in Azure later. Only configuration and adapters change |

## 7. Success metrics (pilot, reviewed after 4 weeks)

| Metric | Target |
|---|---|
| Days used per week | At least 4 |
| 👍 rate on briefings and answers | At least 70% |
| Citation correctness (eval set) | At least 90% |
| Follow-up extraction precision (eval set) | At least 80% |
| Actions executed without approval | 0 |
| Median time to find a document or email | Under 30 s, compared with a manual search baseline |
| Self-reported time saved | At least 30 minutes a day |

## 8. Assumptions and open questions

| # | Item | Status |
|---|---|---|
| Q1 | IT approves Part A as requested | Open. The request has been drafted ([docs/it-request.md](../it-request.md)) |
| Q2 | A local 4–9B model is good enough for drafting and extraction in English and Arabic | Answered for drafting by the December 2026 bake-off ([report](../../evals/reports/bakeoff-2026-12.md)): `ministral-3:8b` scores 4.68 of 5 with a cloud judge (EN 4.57, AR 4.84), above the 4.0 gate. But every model invents a missing fact ("our decision") instead of asking, which Phase 3 must handle by asking first, and some copied planted links or addresses, which the draft check now blocks. Still to do: a human spot check of Arabic drafts (the judge misses grammar slips), and extraction (Phase 3). If not good enough, ask for a governed paid model |
| Q3 | The tenant allows Graph access to meeting transcripts | Open (Part B) |
| Q4 | The company has no Microsoft 365 Copilot licences | Assumed. If that changes, the Copilot Retrieval API can plug into the retriever interface |
| Q5 | Most Teams messages the user wants to send go to existing chats (Graph can't start a new chat with `ChatMessage.Send`) | Assumed. Starting new chats would need `Chat.Create` later |
| Q6 | The pilot PC is on during working hours | Assumed, as in the Security Briefing pilot |

## 9. Build vs buy

| Option | Strengths | Weaknesses for us |
|---|---|---|
| **Microsoft 365 Copilot** | Deep integration, Microsoft-hosted, enterprise-grade grounding | Paid licence per user. Little control over approvals, follow-up tracking or local-only processing |
| **Copilot Studio agent** | Low-code, Microsoft-hosted, connectors | Usage-based billing. Our custom approvals, evals and retrieval are hard to express. Less portfolio value |
| **Work IQ MCP + our own agent** | Microsoft-hosted M365 tools behind MCP | Usage-based billing, plus admin setup in Copilot Studio with an Azure subscription. Not free for a pilot |
| **Build (this project)** | Free pilot, company data stays on the PC, our own approval and follow-up logic, strong learning and portfolio value | We maintain it, local model quality limits, and it only runs while the PC is on |

**Decision:** build the pilot. Use Copilot as the quality benchmark. If the company buys Copilot licences, its Retrieval API can replace or supplement our retrieval behind the same interface (see [03 · AI design](03-ai-design.md)).

## 10. Prioritisation matrix

Each capability from the original brief is scored as follows:

- **V** (user value), 1–5.
- **B** (business impact), 1–5.
- **C** (complexity), 1–5, where 5 is hardest.
- **Priority** = V + B − C.

The decision also reflects dependencies: **AC** = needs admin consent, **Lic** = needs a licence, **Infra** = needs hosting we don't have.

| Area | Capability | V | B | C | Priority | Dependency | Decision |
|---|---|---|---|---|---|---|---|
| Knowledge | Ask questions about OneDrive/SharePoint documents | 5 | 4 | 3 | 6 | – | **Phase 2** |
| | Retrieve and summarise documents | 5 | 4 | 2 | 7 | – | **Phase 2** |
| | Search across authorised files | 5 | 4 | 2 | 7 | – | **Phase 2** |
| | Answers with citations and links | 5 | 5 | 2 | 8 | – | **Phase 2** (core) |
| | Extract information from PDF, Word, Excel, PowerPoint | 4 | 3 | 3 | 4 | – | **Phase 2** (text; scanned PDFs later) |
| | Search organisational knowledge (SharePoint) | 4 | 4 | 3 | 5 | – | **Phase 2** |
| | Compare document versions | 2 | 2 | 4 | 0 | – | Later |
| Email | Search and summarise emails | 5 | 4 | 2 | 7 | – | **Phase 1–2** |
| | Understand threads | 4 | 3 | 2 | 5 | – | **Phase 2** |
| | Generate contextual replies | 5 | 4 | 3 | 6 | – | **Phase 3** |
| | Create drafts | 4 | 3 | 1 | 6 | – | **Phase 3** |
| | Send after confirmation | 5 | 4 | 2 | 7 | – | **Phase 3** |
| | Identify emails requiring action | 4 | 4 | 3 | 5 | – | **Phase 1** (simple), refined in 3 |
| | Extract commitments and deadlines | 5 | 4 | 3 | 6 | – | **Phase 3** |
| | Identify unanswered messages | 5 | 4 | 3 | 6 | – | **Phase 3** |
| | Schedule emails (send later) | 2 | 2 | 4 | 0 | No documented Graph support | Not doing (pilot) |
| Calendar | Retrieve schedule | 5 | 3 | 1 | 7 | – | **Phase 1** |
| | Identify conflicts | 3 | 2 | 1 | 4 | – | **Phase 1** (in briefing) |
| | Prepare meeting briefings | 5 | 4 | 3 | 6 | – | **Phase 2** |
| | Find available meeting times | 4 | 3 | 2 | 5 | – | **Phase 3** |
| | Create meetings | 4 | 3 | 2 | 5 | – | **Phase 3** |
| | Update, reschedule or cancel meetings | 4 | 3 | 2 | 5 | – | **Phase 3** |
| | Recommend focus periods | 2 | 2 | 2 | 2 | – | Later |
| Teams | Summarise 1:1 and group chats | 4 | 3 | 2 | 5 | – | **Phase 2** |
| | Answer questions about previous discussions | 4 | 4 | 3 | 5 | – | **Phase 2** |
| | Draft and send chat replies | 4 | 3 | 2 | 5 | – | **Phase 3** |
| | Decisions and action items from chats | 4 | 4 | 3 | 5 | – | **Phase 3** (follow-ups) |
| | Conversations needing attention | 3 | 3 | 3 | 3 | – | **Phase 3** (part of follow-ups) |
| | Summarise channels | 4 | 3 | 3 | 4 | AC | **Phase 4** |
| | Reconstruct context across conversations | 4 | 3 | 4 | 3 | – | Later (ask & find covers the basics) |
| Meetings | Retrieve transcripts | 4 | 4 | 3 | 5 | AC | **Phase 4** |
| | Meeting minutes, decisions, action items, owners, deadlines | 5 | 4 | 3 | 6 | AC | **Phase 4** |
| | Follow-up email after a meeting | 4 | 3 | 2 | 5 | AC | **Phase 4** |
| | Meeting discussion → Planner/To Do tasks | 4 | 4 | 3 | 5 | AC | **Phase 4** |
| | Live meeting participation | 3 | 3 | 5 | 1 | Infra, AC (Azure-hosted calling bot, application permissions) | Not doing |
| Productivity | Daily AI briefing | 5 | 4 | 2 | 7 | – | **Phase 1** |
| | Commitment tracker / follow-up detection | 5 | 4 | 3 | 6 | – | **Phase 3** |
| | Meeting preparation | 5 | 4 | 3 | 6 | – | **Phase 2** |
| | Email prioritisation | 4 | 3 | 3 | 4 | – | **Phase 1** (simple) |
| | Intelligent reminders | 4 | 3 | 3 | 4 | – | **Phase 3** (in briefing), **4** (proactive) |
| | Work memory across sources | 4 | 4 | 4 | 4 | – | Partly **Phase 2–3** (search + commitments) |
| | Focus-time recommendations | 2 | 2 | 2 | 2 | – | Later |
| Automation | Post-meeting automation (minutes → tasks → follow-up) | 4 | 4 | 3 | 5 | AC | **Phase 4** |
| | Send reminders | 3 | 3 | 3 | 3 | – | **Phase 4** |
| | Workflows from natural language | 3 | 4 | 5 | 2 | – | Later |
| | Automate recurring tasks | 3 | 3 | 4 | 2 | – | Later (the briefing is the built-in one) |
| | Triggers on incoming email | 3 | 3 | 4 | 2 | – | Later |
| | Generate approval requests | 3 | 3 | 4 | 2 | – | Later |
| | Power Automate integration | 2 | 3 | 4 | 1 | Lic (premium HTTP trigger) | Later |
| Projects | Summarise project discussions | 3 | 3 | 3 | 3 | AC (channels) | **Phase 4** |
| | Overdue tasks | 3 | 3 | 2 | 4 | – | Later |
| | Track project decisions | 3 | 3 | 3 | 3 | – | Later |
| | Project status reports | 3 | 4 | 4 | 3 | – | Later |
| | Project blockers | 3 | 3 | 4 | 2 | – | Later |
| | Dependencies | 2 | 3 | 5 | 0 | – | Later |
| | Team workload insights | 2 | 2 | 3 | 1 | Monitoring risk | **Not doing** |
| Advanced | Multilingual (English and Arabic) | 5 | 4 | 3 | 6 | – | **MVP** (core requirement) |
| | Business report generation | 3 | 3 | 4 | 2 | – | Later |
| | Employee onboarding assistant | 3 | 3 | 4 | 2 | – | Later (a separate product) |
| | Organisational knowledge memory | 3 | 4 | 5 | 2 | – | Later |
| | Expertise and people finder | 3 | 3 | 4 | 2 | `/me/people` in maintenance mode | Later |
| | Proactive business alerts | 3 | 3 | 4 | 2 | – | Later |
| | Natural-language analytics | 2 | 3 | 5 | 0 | No data source defined | Not doing |
| | Presentation creation | 2 | 2 | 4 | 0 | – | Not doing |

## 11. Not doing (and why)

| Item | Why not |
|---|---|
| Joining live meetings | Needs a calling bot hosted in Azure with admin-consented application permissions. Far beyond a local pilot |
| Team workload insights, or analysing colleagues | Reads as employee monitoring. Only the signed-in user's own data is used |
| Deleting emails, events or messages | Deferred at the user's request. Cancelling a meeting the user organises is supported (Phase 3) |
| Sharing files, bulk actions | Higher risk. Not needed for the MVP |
| Scheduled ("send later") email | No documented Graph support. Outlook's own scheduled send remains available to the user |
| Presentation creation, analytics, report generation | Each is a product in itself. Low value for the pilot |
| Several companies (multi-tenant) | One company. The single-tenant app registration already isolates it |
| Autonomous actions | Every change is confirmed by a person |
