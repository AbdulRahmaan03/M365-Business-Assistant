# IT request: M365 Business Assistant (AI assistant pilot for Teams and Microsoft 365)

## Email to send

**Subject:** Request: Entra app registration for an AI assistant pilot (delegated Microsoft 365 access)

> Hi [IT team],
>
> I'm piloting an AI assistant to speed up my work in Microsoft 365. It finds information in my own mail, calendar, files and Teams chats, prepares meeting briefings, and drafts replies, meeting changes and chat messages. I confirm everything before it is sent.
>
> It runs only on my PC and signs in as me, so it can only see what I can already see. All AI processing of company content happens on a local model on my PC; no company content goes to external AI services. It never sends, changes or cancels anything without my confirmation, and it has no delete function.
>
> To start, I need an app registration with delegated Microsoft Graph permissions (**Part A** below). Parts B and C come later. I've listed them now so you can see the full scope.
>
> Could you please:
> 1. Register the app as described in Part A, and send me the client ID, tenant ID and client secret securely (not by plain email), with the secret's end date.
> 2. Grant consent for the listed delegated permissions, if user consent is restricted in our tenant.
> 3. Confirm that my laptop's disk is BitLocker-encrypted.
>
> I'm happy to walk you through it or adjust anything.
>
> Thanks,
> [Your name]

---

## What it is

A pilot AI assistant for one employee (the requester). It helps them find information in their own Outlook mail, calendar, OneDrive and SharePoint files and Teams chats. It also prepares meeting briefings and drafts replies, meeting changes and chat messages.

It runs on the requester's PC and uses **delegated access**: it signs in as the user and can only see what the user can already see.

**AI and company data**
- **AI stays on the PC.** All AI processing of company content happens on a local model on the requester's PC (Ollama). No email, file or chat content is sent to external AI services. Free cloud AI services are used only with made-up test data.
- **Nothing happens without confirmation.** The assistant never sends, changes or cancels anything until the user confirms it on a preview card. The pilot has no delete function, even though `Mail.ReadWrite` and `Calendars.ReadWrite` would technically allow deleting.
- **The cache expires.** To keep answers fast, the assistant caches recently used content in a local database on the PC, reachable only from the PC itself. Cached items expire after 14 days, and the user can wipe the cache at any time. Please confirm that the PC's disk is BitLocker-encrypted.
- **Logs hold no content.** Activity logs record what was done and who approved it, but not message bodies or document text.

There are three parts:
- **A** is needed now, for the pilot on this PC with one user.
- **B** comes later (in roughly 2–3 months), for testing inside Microsoft Teams and adding meeting transcripts and Teams channels.
- **C** is for a possible wider rollout and will be a separate request.

---

## A. Pilot (now): app registration with delegated sign-in

Please register an app in **Microsoft Entra ID → App registrations**:

| Setting | Value |
|---|---|
| Name | `M365 Business Assistant (pilot)` |
| Supported account types | **Single tenant** (this organization only). Please also send the **Directory (tenant) ID**. |
| Redirect URI | Platform **Web**: `http://localhost:8000/auth/callback`. The app runs on the requester's PC during the pilot. |
| Client secret | 6–12 months. **Please tell us the end date**, so we can renew it in time. |
| Who can sign in | In **Enterprise applications → the app → Properties**, set **Assignment required** to **Yes**, and assign only the requester. |

Please send the **Application (client) ID**, **Directory (tenant) ID** and **client secret** to the requester securely (not by plain email).

### API permissions (Microsoft Graph, delegated)

Microsoft's permissions reference marks none of these as needing admin consent. If user consent is restricted in our tenant, please **grant admin consent** for them.

| Permission | Why it's needed |
|---|---|
| `openid`, `profile`, `offline_access`, `User.Read` | Sign in, read the user's own profile, stay signed in |
| `User.ReadBasic.All` | Find colleagues by name ("the proposal from Ahmed") |
| `People.Read` | Rank the colleagues the user works with most |
| `MailboxSettings.Read` | Read the user's time zone and working hours |
| `Mail.Read`, `Calendars.Read` | Search mail and meetings. Microsoft's search API lists these read permissions. They give no access beyond `Mail.ReadWrite` and `Calendars.ReadWrite` below |
| `Mail.ReadWrite` | Read mail, and create drafts and replies in the Drafts folder |
| `Mail.Send` | Send an email, reply or forward, only after the user confirms |
| `Calendars.ReadWrite` | Read the calendar. Create, update or cancel the user's meetings, and accept or decline invitations, only after the user confirms |
| `Calendars.Read.Shared` | Suggest meeting times that suit everyone (the find-meeting-times API requires this permission) |
| `Files.Read.All` | Search and read files the user can open in OneDrive and Teams |
| `Sites.Read.All` | Search and read SharePoint documents the user can open |
| `Chat.Read` | Read the user's 1:1 and group chats, to summarise them or answer questions |
| `ChatMessage.Send` | Send a message in one of the user's existing chats, only after the user confirms |
| `Tasks.ReadWrite` | Create To Do and Planner tasks, only after the user confirms |

The pilot app can be deleted after part C is live.

---

## B. Teams testing, meetings and channels (later, roughly 2–3 months)

1. **Custom app upload** for the requester: in the Teams admin center, go to *Teams apps → Setup policies* and set **Upload custom apps** to **On**. This lets the requester test the assistant in their own Teams.
2. **Bot registration**, using the same app ID.
   - Preferred: an **Azure Bot** resource (pricing tier **Free**, type **Single Tenant**) in an existing Azure subscription. IT can create it, or give the requester access to a small resource group. Either way, the requester needs to be able to set the bot's messaging endpoint.
   - If no Azure subscription is available: allow the requester to register the bot in the Teams Developer Portal (a "Teams-managed registration"). This creates its own app registration, so it may need IT to allow that.
3. **Microsoft Dev Tunnels** allowed: the `devtunnel` tool, with the requester signing in with their work account. This is how Teams reaches the assistant on the PC over HTTPS.
   - Only the Teams messaging endpoint is exposed. Because Teams itself calls it, that one port allows anonymous tunnel access, and the assistant checks that every request really comes from Teams.
   - Sign-in and admin pages stay reachable from the PC only.
4. **Additional delegated permissions:**

   | Permission | Admin consent | Why |
   |---|---|---|
   | `OnlineMeetings.Read` | No | Find a meeting's details from its calendar entry |
   | `OnlineMeetingTranscript.Read.All` | **Yes** | Read transcripts of the user's meetings, to draft minutes and action items |
   | `Team.ReadBasic.All`, `Channel.ReadBasic.All` | No | List the user's teams and channels |
   | `ChannelMessage.Read.All` | **Yes** | Read channel conversations, to summarise them. Microsoft's search also needs it to search the user's own chats |
   | `ChannelMessage.Send` | No | Post a channel reply, only after the user confirms |

5. Please confirm that **Graph access to meeting transcripts** is not turned off for our tenant. If it is, the transcript API returns `GraphAccessToTranscriptsDisabled`.

---

## C. Wider rollout (later, separate request)

If the pilot goes well, we'll send a separate request with sizing and costs. It would cover:
- a server (a company VM with Docker, or Azure)
- a managed database and secret storage (Key Vault)
- monitoring
- Teams single sign-on, and publishing the app to selected users through the Teams admin center
- an approved AI model for company data

Three permission notes for that request:
- File sharing would need `Files.ReadWrite.All`.
- Starting new Teams chats (rather than posting in existing ones) would need `Chat.Create`.
- Deleting needs no new permission. It stays switched off in the app until it is deliberately enabled.
