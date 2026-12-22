# 04 · Microsoft 365 integration: Graph, permissions and sign-in

> Covers brief items **5 (Microsoft Graph integration matrix)** and **6 (authentication and authorisation design)**.
> The facts here were checked on Microsoft Learn on 8 December 2026. Status labels: **GA** = in Graph v1.0 · **Beta** · **Deprecated** · **Not verified** = not confirmed on a Microsoft page yet, so check it in the phase named.
> This document is the single source for permission names. [docs/it-request.md](../it-request.md) and [05 · Security](05-security-governance.md) must match it.

## 1. Principles

1. **Delegated access only.** The assistant always acts as the signed-in user, through Microsoft Graph, with the user's own permissions. It never uses application permissions, a service account or another person's mailbox.
2. **Graph decides who can see what.** We don't copy or re-implement Microsoft 365 permissions. Every search runs as the user, and Microsoft trims the results to what that user can open (see [03 · AI design](03-ai-design.md#6-retrieval-rag) for how the local cache stays permission-safe).
3. **Least privilege, phase by phase.** Each scope has a written reason (section 5). We ask for Part A now and Part B only when Phase 4 starts.
4. **v1.0 only in product code.** Beta endpoints may be tried in a spike, but they never ship.
5. **Reads run freely; writes need approval.** Every Graph call that sends, creates, changes, cancels or responds goes through the approval gate in [05 · Security](05-security-governance.md#7-approval-framework).
6. **Polite client.** The client follows Microsoft's throttling rules, pages through results, and never retries a write automatically (section 8).

## 2. Delegated vs application permissions

| | Delegated (what we use) | Application (what we don't use) |
|---|---|---|
| Who the app acts as | The signed-in user | The app itself, with no user |
| What it can reach | Only what that user can already open | Potentially every mailbox, chat or site in the tenant |
| Consent | The user, or an admin on their behalf. Most of our scopes need no admin consent | Always admin consent |
| Works when the user is away? | Yes, through the refresh token, until the user signs out or the token is revoked | Yes |
| Risk if compromised | One user's data | The whole tenant |
| Bulk APIs (`getAllMessages`, `getAllTranscripts`) | Not available | Available |

Delegated access keeps the blast radius to one person and matches the brief: *"Respect the signed-in employee's existing Microsoft 365 permissions."* We lose the bulk APIs, and we accept that.

## 3. Pilot sign-in and identity linking

During the pilot, Graph sign-in happens in the browser on this PC, separately from Teams. This keeps the pilot independent of bot SSO, which needs an Azure Bot resource (section 4).

**How it works**
- **Flow.** OAuth 2.0 authorization code flow with PKCE, using MSAL Python as a **confidential client** (the app has a client secret). The redirect URI is `http://localhost:8000/auth/callback`. Entra allows plain `http` only for `localhost`.
- **Protection.** MSAL's `initiate_auth_code_flow` / `acquire_token_by_auth_code_flow` generate and check `state`, the PKCE verifier and `nonce`. We also check that the token's `tid` is our tenant.
- **Token storage.** Tokens are kept in a per-user MSAL cache file under `runtime/token-cache/`, encrypted with Windows DPAPI through `msal-extensions`. Tokens are never written to the database, logs or prompts.
- **Using tokens.** Each Graph call gets a token from `acquire_token_silent`, which refreshes it when needed. If refresh fails (for example after a password reset, revocation or an expired session), the bot sends a new sign-in card.
- **Sign-out.** The cache file and account are removed, and the event is audited.
- **Company controls still apply.** The user signs in in their normal browser on a company-managed PC, so MFA and Conditional Access work as usual.

**Linking the Teams user to the Entra user.** Every Teams message carries the sender's Entra object ID (`from.aadObjectId`). The ID token from sign-in carries `oid`. They must be the same person.

1. An unknown Teams user writes to the bot. The bot creates a **one-time link code**: 128 random bits, stored hashed, valid for 10 minutes, usable once, and tied to that `aadObjectId`.
2. The bot replies with a sign-in card that links to `http://localhost:8000/auth/login?link=<code>`.
3. After sign-in, the callback checks `tid` = our tenant and `oid` = the `aadObjectId` the code was issued for. If they differ ("signed in with a different account"), nothing is linked and the attempt is audited.
4. The user clicks **I've signed in** on the card, and the bot confirms. No proactive message is needed.

**Agents Playground exception.** The Playground sends a mock user, whose ID can't match a real `oid`. When `APP_ENV=local`, and only then, the link step binds the Playground user to the account that signed in. In local mode the bot also accepts unauthenticated requests, as the Playground requires, so the app refuses to start in local mode unless both ports are bound to `127.0.0.1`. Real Teams (Phase 4) always uses the strict `oid` match.

**As built (Phase 1, 14 December 2026).** The code is in `src/m365_assistant/identity/` and `web/`.
- **When.** Sign-in runs only with `DATA_MODE=real`. With synthetic data there's no sign-in, and the bot answers as before.
- **Permissions.** Sign-in asks for every delegated Part A permission in [section 5](#5-consent-plan-by-phase) at once, so the user consents once for Phases 1–3. A unit test fails if the code's list and section 5 differ. MSAL adds `openid`, `profile` and `offline_access`. The account picker always shows (`prompt=select_account`), so the user picks the right account.
- **One browser.** `/auth/login` sets a random `HttpOnly`, `SameSite=Lax` cookie for 10 minutes, and the callback must bring it back. A callback URL opened in another browser links nothing. Each `state` works once.
- **Second accounts.** In local mode, once the Playground user is linked, signing in with a different account is refused until that link is removed.
- **What's stored.** The `users` row (Entra `oid`, tenant, display name from the ID token, Teams ID), the hashed link code, and audit rows for `signin` (linked or refused, with a reason code) and `signout`. No Graph call is made at sign-in.
- **Sign-out** (`sign out` in the chat) deletes the user's encrypted cache file. The link stays, so signing in again must use the same account.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant T as Teams or Agents Playground
    participant B as Bot endpoint (port 3978)
    participant W as Sign-in web (port 8000, localhost only)
    participant E as Microsoft Entra ID
    participant D as Postgres
    U->>T: brief me
    T->>B: Message activity with aadObjectId
    B->>D: Is this Teams user linked?
    D-->>B: No
    B->>D: Save hashed one-time link code (10 min)
    B-->>T: Sign-in card with link to localhost
    U->>W: Opens the link in the browser on this PC
    W->>E: Authorization request with PKCE, state and nonce
    E-->>U: Sign-in, MFA and consent screens
    E->>W: Redirect to /auth/callback with code and state
    W->>E: Redeem code with client secret and PKCE verifier
    E-->>W: ID token (oid, tid), access token, refresh token
    W->>W: Check tid and that oid matches aadObjectId
    W->>D: Link Teams user to oid and mark code used
    W->>W: Save tokens in DPAPI-encrypted cache file
    W-->>U: Signed in, return to Teams
    U->>T: Clicks I have signed in
    T->>B: Card action
    B-->>T: You are signed in as the user
```

## 4. Production: Teams single sign-on and on-behalf-of

The localhost flow only works on the user's own PC. A wider rollout (IT request Part C) uses Teams single sign-on (SSO):

| Item | Production design |
|---|---|
| Bot registration | **Azure Bot** resource, type **Single Tenant**. A Teams-managed registration can't do SSO or OAuth, so it isn't enough for production. Multi-tenant bot creation is deprecated |
| User token | An OAuth connection on the Azure Bot (Microsoft Entra ID v2, redirect `https://token.botframework.com/.auth/web/redirect`), plus Teams SSO: an exposed API scope, authorised Teams client IDs, an application ID URI as the token exchange URL, and `webApplicationInfo` in the manifest |
| Graph access | The backend exchanges the user's SSO token for a Graph token with the **on-behalf-of** flow. Permissions stay delegated |
| Where SSO works | 1:1 and group chats, not channels (per Microsoft's bot SSO overview) |
| Credentials | A certificate or a managed identity with a federated credential instead of a client secret, stored in Key Vault |
| Token cache | Shared, encrypted, keyed by user |
| Change notifications | Possible, because there is a public HTTPS endpoint (section 9) |

Docs: [bot SSO overview](https://learn.microsoft.com/en-us/microsoftteams/platform/bots/how-to/authentication/bot-sso-overview) · [configure OAuth](https://learn.microsoft.com/en-us/microsoftteams/platform/bots/how-to/authentication/configure-oauth) · [registration types](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/choose-agent-registration-type) · [on-behalf-of flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow).

## 5. Consent plan by phase

This table is the source for [docs/it-request.md](../it-request.md). The "admin consent" values come from Microsoft's [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference). A tenant's own policy can still require admin approval for scopes marked No.

| Phase | Delegated permission | Admin consent | Why | IT request |
|---|---|---|---|---|
| 0 | None. Phase 0 runs against the mock Graph | – | – | – |
| 1–3 | `openid`, `profile`, `offline_access`, `User.Read` | No | Sign in, read own profile, stay signed in | Part A |
| 1–3 | `User.ReadBasic.All` | No | Resolve colleagues' names | Part A |
| 1–3 | `People.Read` | No | Rank the people the user works with | Part A |
| 1–3 | `MailboxSettings.Read` | No | Time zone and working hours | Part A |
| 1–3 | `Mail.Read`, `Calendars.Read` | No | Mail and meeting search (G6, G21), which the Search API documents with these read scopes. No access beyond the read-write scopes below | Part A |
| 1–3 | `Mail.ReadWrite` | No | Read mail, create and edit drafts | Part A |
| 1–3 | `Mail.Send` | No | Send a reviewed draft, after approval | Part A |
| 1–3 | `Calendars.ReadWrite` | No | Read the calendar; create, update or cancel meetings and answer invitations, after approval | Part A |
| 1–3 | `Calendars.Read.Shared` | No | `findMeetingTimes` requires it | Part A |
| 1–3 | `Files.Read.All` | No | Search and read files the user can open | Part A |
| 1–3 | `Sites.Read.All` | No | Search and read SharePoint content the user can open | Part A |
| 1–3 | `Chat.Read` | No | Read the user's 1:1 and group chats | Part A |
| 1–3 | `ChatMessage.Send` | No | Send in an existing chat, after approval | Part A |
| 1–3 | `Tasks.ReadWrite` | No | Create To Do and Planner tasks, after approval | Part A |
| 4 | `OnlineMeetings.Read` | No | Find a meeting from its calendar join link | Part B |
| 4 | `OnlineMeetingTranscript.Read.All` | **Yes** | Read transcripts of the user's meetings | Part B |
| 4 | `Team.ReadBasic.All`, `Channel.ReadBasic.All` | No | List the user's teams and channels | Part B |
| 4 | `ChannelMessage.Read.All` | **Yes** | Read channel conversations; also needed for chat search (G37), checked 15 Dec 2026 | Part B |
| 4 | `ChannelMessage.Send` | No | Post a channel reply, after approval | Part B |
| Later | `Files.ReadWrite.All` | No | Only if file sharing is added | Part C |
| Later | `Chat.Create` | Not verified | Only if starting new chats is added | Part C |

**Registration settings (Part A):** single tenant · Web redirect `http://localhost:8000/auth/callback` · client secret valid 6–12 months, with its end date recorded · **Assignment required = Yes** with only the pilot user assigned.

**Why both read and read-write scopes.** The Search API lists `Mail.Read` for messages and `Calendars.Read` for events. We couldn't confirm that it also accepts `Mail.ReadWrite` and `Calendars.ReadWrite`, so Part A asks for both rather than risk a second request to IT. Neither needs admin consent, and neither adds access beyond the read-write scopes.

## 6. Graph integration matrix

Every Graph call in the code must have a row here (rule 2 in [AGENTS.md](../../AGENTS.md)). In the permission column, **least** is Microsoft's least-privileged delegated permission, and **ours** is the scope we hold that covers it.

### 6.1 Identity and people

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G1 | Own profile | `GET /me` | User.Read · User.Read | 1 | GA | [user-get](https://learn.microsoft.com/en-us/graph/api/user-get) |
| G2 | Find colleagues by name | `GET /users?$search="displayName:…"&$count=true` with header `ConsistencyLevel: eventual` | User.ReadBasic.All · User.ReadBasic.All | 1 | GA | [user-list](https://learn.microsoft.com/en-us/graph/api/user-list) |
| G3 | Rank people the user works with | `GET /me/people?$search=…` | People.Read · People.Read | 1 | GA, but in **maintenance mode** | [user-list-people](https://learn.microsoft.com/en-us/graph/api/user-list-people) |
| G4 | People search (Microsoft's recommended replacement) | `POST /search/query` with `person` | Not verified | Later | Beta (example uses beta) · Not verified | [search-concept-person](https://learn.microsoft.com/en-us/graph/search-concept-person) |
| G5 | Time zone and working hours | `GET /me/mailboxSettings` | MailboxSettings.Read · MailboxSettings.Read | 1 | GA | [user-get-mailboxsettings](https://learn.microsoft.com/en-us/graph/api/user-get-mailboxsettings) |

### 6.2 Mail

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G6 | Search mail (KQL, newest first; `enableTopResults` puts the top 3 by relevance first) | `POST /search/query` with `message` alone, `size` ≤ 25 | Mail.Read · Mail.Read | 1 | GA | [search-concept-messages](https://learn.microsoft.com/en-us/graph/search-concept-messages) |
| G7 | Read a message as plain text, or only where replies go (`$select=id,replyTo`, through G51: the briefing's Reply-To warning for its five emails, kept out of G10's `$select` so that query stays as checked) | `GET /me/messages/{id}` with `Prefer: outlook.body-content-type="text"` | Mail.Read · Mail.ReadWrite | 1 | GA | [message-get](https://learn.microsoft.com/en-us/graph/api/message-get) |
| G8 | List mail across folders: the briefing's unread mail since a time (`$filter=isRead eq false and receivedDateTime ge {time}` with `parentFolderId`), the folders holding unread mail (`$filter=isRead eq false&$select=parentFolderId&$top=500`, two pages at most), and a thread | `GET /me/messages?$filter=conversationId eq '{id}'` | Mail.Read · Mail.ReadWrite | 1 | GA · Checked 15 Dec 2026: the thread filter works, but not with `$orderby` (`InefficientFilter`), so code sorts. Pages of 1 to 1000 messages (Microsoft Learn, 22 Dec 2026). The unread filters: checked 22 Dec 2026 ([section 11](#11-real-tenant-checks-phase-1-day-1)) | [user-list-messages](https://learn.microsoft.com/en-us/graph/api/user-list-messages) |
| G9 | Attachment names (for citations, not content) | `GET /me/messages/{id}/attachments?$select=name,contentType,size` | Mail.Read · Mail.ReadWrite | 2 | GA · Checked 15 Dec 2026: works with Part A | [message-list-attachments](https://learn.microsoft.com/en-us/graph/api/message-list-attachments) |
| G10 | New inbox mail, for triage | `GET /me/mailFolders/inbox/messages/delta` | Mail.ReadBasic · Mail.ReadWrite | 1 | GA | [message-delta](https://learn.microsoft.com/en-us/graph/api/message-delta) |
| G11 | New sent mail, for follow-ups | `GET /me/mailFolders/sentitems/messages/delta` | Mail.ReadBasic · Mail.ReadWrite | 3 | GA | [message-delta](https://learn.microsoft.com/en-us/graph/api/message-delta) |
| G52 | A mail folder's name and unread count, by ID or well-known name, through G51: the briefing names the folders the user made, counts their unread mail as Outlook does, and finds the folders it skips (`sentitems`, `drafts`, `deleteditems`, `junkemail`, `outbox`, `archive`, `scheduled`, `conversationhistory`, `clutter`, `syncissues`, `conflicts`, `localfailures`, `serverfailures`). v1.0 has no `wellKnownName` property, so the names are read to learn their IDs | `GET /me/mailFolders/{id}?$select=id,displayName,unreadItemCount` | Mail.ReadBasic · Mail.ReadWrite | 1 | GA · Well-known names checked on Microsoft Learn, and in a batch on the tenant, 22 Dec 2026 ([section 11](#11-real-tenant-checks-phase-1-day-1)) | [mailfolder-get](https://learn.microsoft.com/en-us/graph/api/mailfolder-get) |
| G12 | Reply draft | `POST /me/messages/{id}/createReply` | Mail.ReadWrite · Mail.ReadWrite | 3 | GA | [message-createreply](https://learn.microsoft.com/en-us/graph/api/message-createreply) |
| G13 | Reply-all draft | `POST /me/messages/{id}/createReplyAll` | Mail.ReadWrite · Mail.ReadWrite | 3 | GA | [message-createreplyall](https://learn.microsoft.com/en-us/graph/api/message-createreplyall) |
| G14 | Forward draft | `POST /me/messages/{id}/createForward` | Mail.ReadWrite · Mail.ReadWrite | 3 | GA | [message-createforward](https://learn.microsoft.com/en-us/graph/api/message-createforward) |
| G15 | New email draft | `POST /me/messages` | Mail.ReadWrite · Mail.ReadWrite | 3 | GA | [user-post-messages](https://learn.microsoft.com/en-us/graph/api/user-post-messages) |
| G16 | Apply edits from the card to the draft | `PATCH /me/messages/{id}` | Mail.ReadWrite · Mail.ReadWrite | 3 | GA | [message-update](https://learn.microsoft.com/en-us/graph/api/message-update) |
| G17 | **Send** the reviewed draft (after approval) | `POST /me/messages/{id}/send` | Mail.Send · Mail.Send | 3 | GA | [message-send](https://learn.microsoft.com/en-us/graph/api/message-send) |
| – | *Not used:* one-step send without a draft | `POST /me/sendMail` | Mail.Send | – | GA | [user-sendmail](https://learn.microsoft.com/en-us/graph/api/user-sendmail) |
| – | *Not used in the pilot:* delete a message | `DELETE /me/messages/{id}` | Mail.ReadWrite | Later | GA | [message-delete](https://learn.microsoft.com/en-us/graph/api/message-delete) |

### 6.3 Calendar

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G18 | Meetings in a date range | `GET /me/calendarView?startDateTime=…&endDateTime=…` with `Prefer: outlook.timezone` | Calendars.ReadBasic · Calendars.ReadWrite | 1 | GA | [user-list-calendarview](https://learn.microsoft.com/en-us/graph/api/user-list-calendarview) |
| G19 | Calendar changes, for precompute | `GET /me/calendarView/delta?startDateTime=…&endDateTime=…` | Calendars.Read · Calendars.ReadWrite | 1 | GA | [event-delta](https://learn.microsoft.com/en-us/graph/api/event-delta) |
| G20 | Meeting detail (attendees, body, join link) | `GET /me/events/{id}` | Calendars.Read · Calendars.ReadWrite | 1 | GA | [event-get](https://learn.microsoft.com/en-us/graph/api/event-get) |
| G21 | Search meetings | `POST /search/query` with `event` alone, `size` ≤ 25 | Calendars.Read · Calendars.Read | 2 | GA | [search API overview](https://learn.microsoft.com/en-us/graph/api/resources/search-api-overview) |
| G22 | Occurrences of a series | `GET /me/events/{id}/instances?startDateTime=…&endDateTime=…` | Calendars.Read · Calendars.ReadWrite | 3 | GA · Checked 15 Dec 2026: works with Part A | [event-list-instances](https://learn.microsoft.com/en-us/graph/api/event-list-instances) |
| G23 | Attendees' free/busy | `POST /me/calendar/getSchedule` | Calendars.ReadBasic · Calendars.ReadWrite | 3 | GA | [calendar-getschedule](https://learn.microsoft.com/en-us/graph/api/calendar-getschedule) |
| G24 | Suggest meeting times | `POST /me/findMeetingTimes` | Calendars.Read.Shared · Calendars.Read.Shared | 3 | GA (delegated only) | [user-findmeetingtimes](https://learn.microsoft.com/en-us/graph/api/user-findmeetingtimes) |
| G25 | **Create** a meeting with a Teams link (after approval; invitations go out immediately) | `POST /me/events` with `isOnlineMeeting`, `onlineMeetingProvider: teamsForBusiness`, `transactionId` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA · Checked 15 Dec 2026: these fields give a Teams join link | [user-post-events](https://learn.microsoft.com/en-us/graph/api/user-post-events) |
| G26 | **Update or reschedule** (after approval) | `PATCH /me/events/{id}` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA | [event-update](https://learn.microsoft.com/en-us/graph/api/event-update) |
| G27 | **Cancel** a meeting the user organises (after approval) | `POST /me/events/{id}/cancel` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA | [event-cancel](https://learn.microsoft.com/en-us/graph/api/event-cancel) |
| G28 | **Accept** an invitation (after approval) | `POST /me/events/{id}/accept` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA | [event-accept](https://learn.microsoft.com/en-us/graph/api/event-accept) |
| G29 | **Tentatively accept** (after approval) | `POST /me/events/{id}/tentativelyAccept` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA | [event-tentativelyaccept](https://learn.microsoft.com/en-us/graph/api/event-tentativelyaccept) |
| G30 | **Decline**, optionally proposing a new time (after approval) | `POST /me/events/{id}/decline` | Calendars.ReadWrite · Calendars.ReadWrite | 3 | GA | [event-decline](https://learn.microsoft.com/en-us/graph/api/event-decline) |
| – | *Not used in the pilot:* delete an event | `DELETE /me/events/{id}` | Calendars.ReadWrite | Later | GA | [event-delete](https://learn.microsoft.com/en-us/graph/api/event-delete) |

### 6.4 Files and SharePoint

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G31 | Search OneDrive, SharePoint and Teams files | `POST /search/query` with `driveItem` and `listItem` (these can be combined; we use `size` ≤ 50) | Files.Read.All or Sites.Read.All · both | 2 | GA | [search-concept-files](https://learn.microsoft.com/en-us/graph/search-concept-files) |
| G32 | File metadata (name, link, modified, eTag) | `GET /drives/{drive-id}/items/{item-id}` | Files.Read · Files.Read.All | 2 | GA · Checked 15 Dec 2026: works with Part A | [driveitem-get](https://learn.microsoft.com/en-us/graph/api/driveitem-get) |
| G33 | Download file content (returns `302` to a pre-authenticated URL: never log it, and fetch it without the `Authorization` header) | `GET /drives/{drive-id}/items/{item-id}/content` | Files.Read · Files.Read.All | 2 | GA | [driveitem-get-content](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content) |
| G34 | Convert an older format to PDF (source file ≤ 2 MB) | `GET /drives/{drive-id}/items/{item-id}/content?format=pdf` | Files.Read · Files.Read.All | 2 (optional) | GA · Checked 15 Dec 2026: redirects to a Microsoft media host (`*.svc.ms`), not SharePoint | [driveitem-get-content-format](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content-format) |
| – | *Not used:* recent files | `GET /me/drive/recent` | Files.Read | – | **Deprecated**: stopped returning data after November 2026 | [drive-recent](https://learn.microsoft.com/en-us/graph/api/drive-recent) |
| – | *Not used:* shared with me | `GET /me/drive/sharedWithMe` | Files.Read.All | – | **Deprecated**: same timeline | [drive-sharedwithme](https://learn.microsoft.com/en-us/graph/api/drive-sharedwithme) |
| – | *Not used:* insights (used, shared) | `GET /me/insights/used` | – | – | **Deprecated**: stopped returning data after November 2026 | [insights-list-used](https://learn.microsoft.com/en-us/graph/api/insights-list-used) |
| – | *Not used in the pilot:* create a sharing link | `POST /drives/{drive-id}/items/{item-id}/createLink` | Files.ReadWrite.All (not requested) | Later | GA · Not verified: permission table | [driveitem-createlink](https://learn.microsoft.com/en-us/graph/api/driveitem-createlink) |

### 6.5 Teams chats

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G35 | List my chats, with members and the last message preview | `GET /me/chats?$expand=members,lastMessagePreview&$top=50` (at most 25 members are returned per chat) | Chat.ReadBasic · Chat.Read | 2 | GA | [chat-list](https://learn.microsoft.com/en-us/graph/api/chat-list) |
| G36 | Read chat messages since a time | `GET /chats/{chat-id}/messages?$orderby=lastModifiedDateTime desc&$filter=lastModifiedDateTime gt {t}&$top=50` | Chat.Read · Chat.Read | 2 | GA | [chat-list-messages](https://learn.microsoft.com/en-us/graph/api/chat-list-messages) |
| G37 | Search chat messages (only the user's own conversations; no sorting) | `POST /search/query` with `chatMessage` alone | Chat.Read + ChannelMessage.Read.All · the same | 2 | GA · Checked 15 Dec 2026: `Chat.Read` alone gets 403; it also needs `ChannelMessage.Read.All` (admin consent, Part B) | [search-concept-chat-messages](https://learn.microsoft.com/en-us/graph/search-concept-chat-messages) |
| G38 | **Send** a message in an existing chat (after approval). It can't create a new chat | `POST /chats/{chat-id}/messages` | ChatMessage.Send · ChatMessage.Send | 3 | GA · Not verified: replying to or quoting a specific message | [chat-post-messages](https://learn.microsoft.com/en-us/graph/api/chat-post-messages) |
| – | *Not available (delegated):* all messages across chats | `GET /users/{id}/chats/getAllMessages` | Application only | – | GA | [chats-getallmessages](https://learn.microsoft.com/en-us/graph/api/chats-getallmessages) |
| – | *Not used in the pilot:* start a new chat | `POST /chats` | Chat.Create (not requested) | Later | GA · Not verified: permission table | [chat-post](https://learn.microsoft.com/en-us/graph/api/chat-post) |

### 6.6 To Do and Planner

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G39 | List To Do lists | `GET /me/todo/lists` | Tasks.Read · Tasks.ReadWrite | 3 | GA | [To Do overview](https://learn.microsoft.com/en-us/graph/todo-concept-overview) |
| G40 | **Create** a To Do task (after approval) | `POST /me/todo/lists/{list-id}/tasks` | Tasks.ReadWrite · Tasks.ReadWrite | 3 | GA | [todotasklist-post-tasks](https://learn.microsoft.com/en-us/graph/api/todotasklist-post-tasks) |
| G41 | List the user's Planner plans | `GET /me/planner/plans` | Tasks.ReadWrite (checked) · Tasks.ReadWrite | 3 | GA · Checked 15 Dec 2026: works with `Tasks.ReadWrite` | [Planner overview](https://learn.microsoft.com/en-us/graph/api/resources/planner-overview) |
| G42 | **Create** a Planner task in a basic plan (after approval). Premium plans aren't available through Graph | `POST /planner/tasks` | Tasks.ReadWrite · Tasks.ReadWrite | 3 | GA | [planner-post-tasks](https://learn.microsoft.com/en-us/graph/api/planner-post-tasks) |

### 6.7 Meetings and transcripts (Part B, Phase 4)

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G43 | Find the online meeting behind a calendar event | `GET /me/onlineMeetings?$filter=JoinWebUrl eq '{joinUrl}'` | OnlineMeetings.Read · OnlineMeetings.Read | 4 | GA | [onlinemeeting-get](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-get) |
| G44 | List a meeting's transcripts (organiser and invitees; meeting not expired) | `GET /me/onlineMeetings/{meeting-id}/transcripts` | OnlineMeetingTranscript.Read.All (admin consent) · same | 4 | GA | [onlinemeeting-list-transcripts](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-list-transcripts) |
| G45 | Transcript text with speakers | `GET /me/onlineMeetings/{meeting-id}/transcripts/{id}/content?$format=text/vtt` | OnlineMeetingTranscript.Read.All · same | 4 | GA | [calltranscript-get](https://learn.microsoft.com/en-us/graph/api/calltranscript-get) |
| – | *Not available (delegated):* all transcripts for a user | `getAllTranscripts` | Application only | – | GA | [onlinemeeting-getalltranscripts](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-getalltranscripts) |

### 6.8 Teams channels (Part B, Phase 4)

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G46 | Teams the user belongs to | `GET /me/joinedTeams` | Team.ReadBasic.All · Team.ReadBasic.All | 4 | GA · Not verified: permission table | [user-list-joinedteams](https://learn.microsoft.com/en-us/graph/api/user-list-joinedteams) |
| G47 | Channels in a team | `GET /teams/{team-id}/channels` | Channel.ReadBasic.All · Channel.ReadBasic.All | 4 | GA · Not verified: permission table | [channel-list](https://learn.microsoft.com/en-us/graph/api/channel-list) |
| G48 | Read channel messages | `GET /teams/{team-id}/channels/{channel-id}/messages` (`$top` ≤ 50) | ChannelMessage.Read.All (admin consent) · same | 4 | GA | [channel-list-messages](https://learn.microsoft.com/en-us/graph/api/channel-list-messages) |
| G49 | **Post** a new channel message (after approval) | `POST /teams/{team-id}/channels/{channel-id}/messages` | ChannelMessage.Send · ChannelMessage.Send | 4 | GA | [channel-post-messages](https://learn.microsoft.com/en-us/graph/api/channel-post-messages) |
| G50 | **Reply** in a channel thread (after approval) | `POST /teams/{team-id}/channels/{channel-id}/messages/{message-id}/replies` | ChannelMessage.Send · ChannelMessage.Send | 4 | GA | [chatmessage-post-replies](https://learn.microsoft.com/en-us/graph/api/chatmessage-post-replies) |

### 6.9 Platform features

| # | Capability | Request (v1.0) | Permission (least · ours) | Phase | Status | Docs |
|---|---|---|---|---|---|---|
| G51 | Batch up to 20 reads in one call (Outlook runs 4 at a time) | `POST /$batch` | The permission of each inner request | 1 | GA | [json-batching](https://learn.microsoft.com/en-us/graph/json-batching) |

### 6.10 Considered and not used

| Option | Why not | Docs |
|---|---|---|
| Microsoft 365 Copilot Retrieval API | Free only with a Copilot licence. Pay-as-you-go is preview, tenant sources only, and excludes OneDrive. Kept as the upgrade path behind our `Retriever` interface | [Retrieval API overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/ai-services/retrieval/overview) |
| Meeting AI insights | Every user needs a Microsoft 365 Copilot licence | [aiInsights](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/ai-services/meeting-insights/onlinemeeting-list-aiinsights) |
| Work IQ MCP server | Needs a Copilot Studio usage-based billing plan with an Azure subscription, a Global Administrator, and admin-consented `WorkIQ.*` scopes | [Work IQ MCP overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/overview) |
| Microsoft's per-workload MCP servers (Mail, Calendar, Teams and others) | Preview, and Microsoft says not to use them for new projects | [tooling servers](https://learn.microsoft.com/en-us/microsoft-agent-365/tooling-servers-overview) |
| Scheduled ("send later") email | No Microsoft page shows that Graph supports it. Not promised | – |

## 7. Licensing and costs

| Item | Cost for the pilot | Notes |
|---|---|---|
| Graph APIs in section 6 | None beyond the user's existing Microsoft 365 licence (Exchange Online, SharePoint/OneDrive, Teams) | Teams APIs haven't been metered since 25 August 2025 ([metered APIs](https://learn.microsoft.com/en-us/graph/metered-api-list)) |
| Agents Playground | Free | Needs Node.js. No tenant, tunnel or app registration |
| Bot registration (Phase 4) | Free | Teams-managed registration needs no Azure subscription. An Azure Bot on the Free tier has unlimited Standard-channel messages, and Teams is a Standard channel |
| Microsoft Dev Tunnels (Phase 4) | Free | Sign in with a work account. Tunnels inactive for up to 30 days are deleted |
| Ollama, PostgreSQL, pgvector | Free and open source | – |
| LangSmith | Free Developer plan: 5,000 traces a month, 14-day retention | Synthetic data only, or real runs with inputs and outputs hidden |
| **Docker Desktop** | **May need a paid subscription.** Docker's terms make it free only for small businesses (fewer than 250 employees *and* less than USD 10 million revenue), personal use, education and open source | If the company is larger, use Docker Engine in WSL 2, Podman, or PostgreSQL installed natively with pgvector. Ask IT which one is approved |
| Copilot, Work IQ, Agent 365 | Not used | See section 6.10 |

## 8. Throttling, paging and batching

**Microsoft's published limits that matter to us** ([throttling limits](https://learn.microsoft.com/en-us/graph/throttling-limits)):

| Service | Limit |
|---|---|
| Outlook (mail, calendar) | 10,000 requests per 10 minutes per app per mailbox, and **4 concurrent requests** per mailbox |
| Teams chat messages (GET and POST) | 20 requests per second per app per tenant, and **1 request per second per chat** |
| Posting a chat or channel message | 1 request per second per user |
| `GET /me/chats` | 1 request per second per user |
| Search API | No number published |
| Online meetings | 2,000 meetings per user per month |

**How our Graph client behaves** (rules for `graph/` in [02 · Architecture](02-architecture.md#8-modules-and-interfaces)):
- **Concurrency.** At most 4 concurrent Outlook requests per user, and at most 1 request per second per chat.
- **Reads.** On `429` or `503`, wait for `Retry-After` (or back off exponentially with jitter), at most 3 attempts. `POST /search/query`, `findMeetingTimes` and `getSchedule` count as reads.
- **Writes.** Never retried automatically. A failed write is reported on the card, and the user decides whether to try again.
- **Creating meetings.** We send a `transactionId`, so a repeated request can't create a duplicate meeting.
- **Paging.** Follow `@odata.nextLink`. For delta queries, keep only the latest `@odata.deltaLink` per user and resource.
- **Batching.** Use `$batch` for independent reads (up to 20 requests). Precompute jobs are spread over time so they don't compete with live questions.
- **Fewer, smaller calls.** Always `$select` the fields we need, use `Prefer: outlook.body-content-type="text"` for mail bodies, and use `Prefer: outlook.timezone` for calendar times.

**As built (Phase 1, `graph/client.py`, 14 December 2026).**
- **Only documented endpoints.** One route table (`graph/routes.py`, one route per row in section 6) serves both the mock and the real client. The client refuses a path with no route before any call. It also refuses a route used the wrong way (a write through a read method, for example), a next link that isn't Graph v1.0, a `$batch` request that isn't a documented GET, and paths with dot segments or backslashes.
- **Retries.** Reads retry on `429`, `503`, `504` and network errors, at most 3 attempts. `Retry-After` is honoured up to 60 seconds; without it the wait is 1 s, then 2 s, plus up to 1 s of jitter.
- **Writes.** POST or PATCH only, each with the approved action's UUID, run once per action ID, and never retried, not even after a network error.
- **Paging.** Up to 20 pages per call. Next links are followed exactly as Graph gives them.
- **Batches.** Graph throttles each request inside a `$batch` on its own, and Outlook allows 4 at a time per mailbox, so some may come back `429`. Only those are sent again, after their `Retry-After`, within the same 3 attempts as other reads. Responses are matched by `id`, because Graph may return them in any order.
- **Downloads.** Follow the redirect only to an https `*.sharepoint.com` host, without the `Authorization` header, up to 25 MB. The host is **Not verified** for our tenant: see section 11.
- **Adapters (Phase 1).** `graph/people.py`, `mail.py` and `calendar.py` turn the Phase 1 rows into typed records. They ask for times in UTC (`Prefer: outlook.timezone="UTC"`) and bodies as plain text, `$select` only the fields used (not on G5, where Microsoft doesn't document it), start the first inbox sync from a given time so it always finishes with a delta link, strip quotes from names before a `$search`, and read several messages with one `$batch`. Contract tests run them against the mock and through the real client, so every request they make passes the route checks. Recorded, scrubbed fixtures from the real tenant are added with the checks in section 11.
- **Tokens and logs.** A missing or expired sign-in, or a `401` from Graph, raises `SignInRequired`, so the bot can show the sign-in card. Logs record the method, the row (for example `G7`), the status and the time taken, never the URL, its query, a body or the token.

## 9. Delta queries vs change notifications

| | Delta queries (pilot) | Change notifications (production) |
|---|---|---|
| How it works | We ask Graph "what changed since my last token?" on a schedule | Graph calls our HTTPS endpoint when something changes |
| Needs | Nothing extra | A public HTTPS endpoint, renewal before expiry (Outlook: up to 10,080 minutes, or 1,440 with resource data; chat messages: 4,320 minutes), a lifecycle URL for Teams resources over one hour, and a certificate for resource data |
| Fit for a PC pilot | Good. Nothing is exposed to the internet | Poor. It would expose more than the bot endpoint |

**Pilot schedule** (working hours, in the user's time zone):

| Source | Method | Interval |
|---|---|---|
| Inbox | `messages/delta` on the inbox (G10) | 5 minutes |
| Unread mail, for the briefing | Unread mail across folders (G8) and the folders' names and counts (G52 through G51): not a delta, so mail marked unread again counts | Every "brief me", and the 07:00 job |
| Sent items (Phase 3) | `messages/delta` on sent items (G11) | 15 minutes |
| Calendar, today to +14 days | `calendarView/delta` (G19) | 15 minutes, plus a fresh read before every meeting prep |
| Chats | No delegated delta for chats: list recent chats (G35), then read new messages per chat by `lastModifiedDateTime` (G36), at most 20 chats per run | 10 minutes |

**Delta gotchas:**
- Message delta allows `$filter` only on `receivedDateTime`.
- It can return `@removed` entries for read/unread changes.
- `calendarView/delta` returns `@removed` for changes outside the range, so we filter them.
- Query parameters go on the first call only, because they're encoded in the token.
- If a delta link is rejected or expires, we start a fresh sync for that resource. Checked on 15 December 2026: a link Graph doesn't know gets `400 BadRequest` for mail and calendar, so the job treats any `400` or `410` from Graph as "start again" ([section 11](#11-real-tenant-checks-phase-1-day-1)).
- Graph writes the inbox delta link with a key segment, `mailFolders('inbox')`. The client matches it to G10 as `mailFolders/inbox`. The mock writes its links the same way, so the contract tests cover it.

## 10. Gotchas and deprecations (design checklist)

| Area | What to know | Our response |
|---|---|---|
| **Search API** | Only one request per call. `message`, `event` and `chatMessage` must each be queried alone. Message and event pages hold at most 25 results, and `from` starts at 0. Mail results come newest first (`enableTopResults` lifts the top 3 by relevance). `total` counts the page, not all matches. It searches only the user's own mailbox, not shared or delegated ones | One parallel search per source, then our own hybrid ranking ([03](03-ai-design.md#6-retrieval-rag)). Never present `total` as "all results" |
| **People** | `/me/people` is in maintenance mode. Microsoft recommends the Search API `person` entity, whose example uses beta | Use `/users` search first and `/me/people` only for ranking. Watch for retirement |
| **Deprecated endpoints** | `/me/drive/recent`, `/me/drive/sharedWithMe` and `/me/insights/used` and `/shared` stopped returning data after November 2026 | Don't use them. Use the files search (G31) |
| **Time zones** | `mailboxSettings.timeZone` comes in Windows *or* IANA format, as the admin configured it. `calendarView` treats times without an offset as UTC | Normalise to IANA with the CLDR Windows-zones table. Always send offsets. Default to Asia/Dubai only when the mailbox setting is missing |
| **Reply recipients** | `createReply` sends to the **Reply-To** addresses if the original has them, not to the sender | After creating the draft, read its real recipients back from Graph, show them on the card, and warn when Reply-To differs from the sender |
| **Draft bodies** | `createReply`, `createReplyAll` and `createForward` take a `comment` *or* a message body, never both (`400`). Forward recipients go in exactly one place | The adapter builds one shape only, and contract tests cover each case |
| **Sending** | `send` returns `202 Accepted`, which means accepted, not delivered | The card says "Sent". Delivery problems arrive as normal bounce emails |
| **New meetings** | Creating an event with attendees sends the invitations immediately, and that can't be turned off | The meeting is created only after approval. Nothing is sent "as a draft" |
| **Editing meetings** | Editing the body of an online meeting without keeping the meeting blob disables the Teams meeting. Attendee-only changes notify only the changed attendees. Moving an occurrence past its neighbours fails (`ErrorOccurrenceCrossingBoundary`) | Never rewrite the body of an online meeting. Append notes only, keeping the original body, and test with a real Teams meeting in Phase 3 |
| **Cancelling** | Only the organiser can cancel (`400` for attendees). Cancelling an occurrence ID cancels just that occurrence. The optional comment goes to all attendees | Offer **Cancel** only to organisers. Others get **Decline**. The card shows occurrence vs series (default: this occurrence) and the attendee count |
| **Responding** | `proposedNewTime` works only on decline or tentative, only if the organiser allows new-time proposals, and only with `sendResponse: true` | Offer "propose a new time" only when `allowNewTimeProposals` is true |
| **File content** | `GET …/content` returns `302` to a pre-authenticated URL. Anyone with that URL can download the file until it expires | Treat the URL as a secret: never log it, cache it or show it. Download it straight away, without our `Authorization` header |
| **PDF conversion** | Only for source files of 2 MB or less | Parse Office formats directly. Use conversion only as a fallback |
| **Chats** | `ChatMessage.Send` can't create a new chat. `$top` is at most 50, and `$expand=members` returns at most 25 members. Sort and filter must use the same property | Send only to existing chats, and tell the user when no chat exists yet |
| **Planner** | Only basic plans work. Updates need `If-Match` with the latest ETag (`412` if stale) | Offer To Do by default and Planner only for basic plans |
| **Transcripts** | Need admin consent. The tenant can turn off Graph access (`GraphAccessToTranscriptsDisabled`) or speaker names (`SpeakerAttributionNotAllowed`). They work for meetings created as calendar events, for the organiser and invitees, while the meeting hasn't expired | Part B asks IT to confirm. If transcripts are unavailable, the assistant says so and offers to work from the user's own notes |
| **Protected Teams APIs** | Microsoft's protected-API page returned `404`. Whether any approval form applies to *delegated* chat reads is **Not verified** | First Phase 2 test. We use only delegated, documented endpoints |

## 11. Real-tenant checks (Phase 1, day 1)

These are the **Not verified** items above, turned into a short test script run with the pilot account as soon as Part A is granted:

Run on 15 December 2026 with `python scripts/tenant_checks.py` and the pilot account. The script uses the app's own Graph client, so it can call only the endpoints in section 6, and it prints only results, status codes, counts and link hosts.

- [x] `conversationId` filter works on `/me/messages` (G8). **With `$orderby` Graph refuses it** (`400 InefficientFilter`), so code sorts the thread.
- [x] Attachment listing, event instances and file metadata work with our scopes (G9, G22, G32). Joined teams and channel lists (G46, G47) wait for Part B, which isn't granted yet.
- [x] The online-meeting fields on `POST /me/events` produce a Teams link (G25), tested in a test meeting with no other attendees. Run on 15 December 2026 with the user's agreement (`--create-test-meeting`): `201`, with a join link on `teams.microsoft.com`, which is on the allow-list. The pilot can't delete, so the user deletes the test meeting in Outlook.
- [x] Chat search (G37): **`Chat.Read` alone is refused** (`403`: Graph asks for `Chat.Read` or `Chat.ReadWrite` together with `ChannelMessage.Read.All`). `ChannelMessage.Read.All` needs admin consent and is in Part B. Until then, Phase 2 finds chats by listing them (G35, G36).
- [x] `GET /me/planner/plans` works with `Tasks.ReadWrite` (G41).
- [x] Delta links (section 9): Graph writes the inbox delta link as `/me/mailFolders('inbox')/messages/delta`, which the client first refused; it now reads `('inbox')` as `/inbox` when matching routes. A token Graph never issued gets **`400 BadRequest`** for both the inbox (G10) and the calendar (G19), not `410`, so the triage job starts a fresh sync on any `400` or `410` from Graph. A truly expired link wasn't seen yet.
- [x] People search with a quoted name (`$search="Name"`) returns matches (G3), the same as without quotes.
- [x] A batch of 20 message reads (G51) completes: 20 of 20 returned `200`, and again on 21 December 2026.
- [x] Reply-To of five messages in one batch (G7 with `$select=id,replyTo`, through G51), for the briefing's Reply-To warning. Added to the script on 17 December 2026 and run on 21 December 2026 with the user's agreement, on its own (`python scripts/tenant_checks.py --only batch`: three Graph requests): 5 of 5 returned `200`. None of the five had a Reply-To, so the warning itself hasn't appeared on real mail yet. If the call fails, the briefing logs the status and comes without that warning.
- [x] File content (G33) redirects to an https `*.sharepoint.com` host. **Converting to PDF (G34) redirects to `*.svc.ms`**, a Microsoft media host, which the client refuses for now; Phase 2 adds it for G34 only.
- [x] The links cards open: messages and events link to `outlook.office365.com`, which is on the allow-list ([05 I5](05-security-governance.md#4-threat-model-stride)). No Teams join link was in the 14-day window; the G25 meeting's link is on `teams.microsoft.com`, also on the allow-list.
- [x] The triage job works end to end: a first sync labelled the inbox, and the stored delta link then returned no changes.
- [x] The briefing's mail read: unread mail since a time across folders and the folder IDs holding unread mail (G8 with `isRead eq false`), then folders by well-known name and by ID in one batch (G52 through G51). Added on 22 December 2026 and run that day with the user's agreement, on its own (`python scripts/tenant_checks.py --only folders`: four Graph requests): both lists returned `200`, all 14 well-known names resolved (`200`), and a folder of the user's own came back with its name and unread count.
- [x] Sign-in passes the tenant's Conditional Access from the localhost redirect. Done on 14 December 2026 with the pilot account and MFA: all 15 Part A permissions were granted, and a token was then refreshed silently from the encrypted cache.
