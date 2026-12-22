# 06 · Teams experience

> Covers brief item **10 (Teams user experience and Adaptive Card designs)**.
> Examples use a fictional company ("DemoCo") and fictional people. Status: draft for review, December 2026.

## 1. Principles

1. **Chat first, cards for structure.** Answers are short text. Anything with parts (a briefing, a list of results, an action to approve) is a card.
2. **Always show where it came from.** Every fact links to the email, file, chat or meeting it came from.
3. **No surprises.** Anything that sends or changes something shows a confirmation card that says exactly what will happen, to whom, and whether it can be undone.
4. **Feel fast on a slow machine.** Show progress within 2 seconds. Precompute the briefing and meeting prep. Stream long answers.
5. **One tap is better than typing.** Cards offer the likely next step ("Draft a reply", "Prep this meeting", "Mark done").
6. **Bilingual by default.** Reply in the language the user wrote in. Arabic cards are laid out right to left.

## 2. Where the assistant lives

| Phase | Surface | Notes |
|---|---|---|
| 0–3 | **Agents Playground**, a 1:1 chat on the PC | No tenant or admin needed. It renders Adaptive Cards (except typeahead, mentions, stage view and full-width cards). It can't emulate SSO, typing indicators, mobile, meetings, dialogs or message extensions |
| 4 | **Microsoft Teams**, a 1:1 chat with the custom app (uploaded for the pilot user) | The same bot. Adds native streaming, AI labels, citations, feedback buttons and prompt starters from the manifest |
| Later | Group chats, meeting side panel, message extension ("Ask about this message") | Out of scope for the pilot |

## 3. Conversation flows

| Flow | User says or does | Assistant does |
|---|---|---|
| First run | Opens the chat, says anything | Welcome text, then a **sign-in card**. After sign-in: "You're set up. Try 'brief me'." plus the help card |
| Morning briefing | "Good morning" or "brief me" (or opens the chat after 07:30) | Shows the **briefing card** in a few seconds: the calendar and unread mail are read again each time, and summaries written earlier are reused, so only new emails wait for the model |
| Meeting prep | "Prepare me for tomorrow's meetings" or taps **Prep** on the briefing | One **meeting prep card** per meeting. Precomputed ones appear at once; others show progress and arrive in under a minute |
| Find | "Find the latest proposal from Ahmed" | If there are two Ahmeds: "Which Ahmed? Ahmed Khan (Finance) / Ahmed Saeed (Logistics)". Then a **results card**. **Phase 1 task 5:** the question is a numbered list in plain text, answered with a number, an ordinal ("the second") or a name. A new request replaces it, and it expires after 15 minutes. Buttons and the results card come with task 7 |
| Ask | "What did we agree with the client last week?" | Progress updates, then an **answer card** with numbered sources. If unsure: "I couldn't find a clear answer. These look closest: …" |
| Summarise | "Summarise the marketing group chat this week" | A short summary with sources and the decisions and open questions it found |
| Reply by email | "Reply to Sarah confirming the revised delivery date" | Finds the email, writes the reply, saves it in Outlook Drafts, and shows the **email approval card** |
| Reschedule | "Move my 3 pm with the logistics team to Thursday" | Finds the meeting, checks attendees' availability, and shows the **meeting change card** with suggested slots |
| Cancel | "Cancel tomorrow's supplier review" | Organiser: the **cancel card** (occurrence vs series, who is notified). Not the organiser: "You're not the organiser, so I can decline it for you instead." |
| Respond to an invitation | "Accept the budget review" or taps on the briefing | **Invitation response card**, with conflicts shown |
| Chat message | "Tell the project group the truck arrives at 4" | Finds the chat (asks if several match) and shows the **chat message card**. If no chat exists: "You don't have a chat with them yet. Start one in Teams and I can post there next time." |
| Task | "Remind me to send the price list on Wednesday" | **Task card** (To Do by default) |
| Follow-ups | "What did I promise this week?" or "Who hasn't replied to me?" | **Follow-ups card**, with **Done**, **Snooze**, **Draft it** and **Draft a nudge** buttons |
| Memory | "What do you remember about me?" or "Forget my alias for Ahmed" | Lists or deletes the stored items |

**Clarifying questions** are short and offer buttons, for example "Which meeting? [Logistics weekly, Tue 15:00] [Logistics pricing, Tue 15:30]". The assistant asks at most one question per turn.

## 4. Progress and streaming

| Situation | Behaviour |
|---|---|
| Anything over 2 seconds | An informative progress update within 2 s: "Searching your mail, files and chats…", "Reading 6 documents…", "Writing the answer…" |
| Long answers in Teams (Phase 4) | Streamed with the Teams SDK (needs `microsoft-teams-apps` 2.0.15 or later). Teams limits apply: a stream times out after 10 minutes, it can't be stopped, and proactive messages can't stream. The final message carries the card |
| Agents Playground | **Checked in Phase 0** (Playground 0.2.31, Teams SDK 2.2.2): an informative update ("Searching your mail, files and chats…") shows at once, the answer then grows piece by piece, and the final message replaces it, in English and in Arabic. The fallback, if a later version stops streaming, is one short progress message, then the result |
| Agent turns (Phase 1 task 5) | "Working on it…" as soon as a request needs the planner, then "Searching your mail…" or "Preparing your briefing…". The reply ends the stream. **Checked in Agents Playground** on 14 December 2026, with the model loaded: the "Which Ahmed?" question in 11.6 s, the results after the answer in 31 ms, the briefing in 40 s. The Playground waits for long turns. The Teams SDK answers Teams' request only when the turn ends, so **check in Phase 4** how real Teams handles turns over 15 seconds. If it times them out, answer at once and send the result as a separate message |
| Background results (meeting prep, briefing) | Shown when asked, at once. Proactive nudges come only in Phase 4, in real Teams |
| Approval cards after a click | The card is replaced in place with a result card ("Sent ✓ 10:41 · Open in Outlook") through `Action.Execute`, so it can't be clicked twice. **Checked in Phase 0** with the `test card` command: an input's value arrives with the click, the card is replaced in place, and the finished card has no buttons |

## 5. Adaptive Card rules

- **Version.** Cards target **Adaptive Cards 1.5**. Teams supports up to 1.6, and 1.5 includes `rtl` and the input labels used here.
- **Actions.**
  - `Action.Execute` (Universal Actions) for every button that changes something, so the bot can return an updated card.
  - `Action.OpenUrl` only for links taken from Graph metadata.
  - At most 4 actions per card.
- **Size.** Teams limits message size (about 28 KB including the card). Cards show the top items and offer **Show more**, and long text links out to Outlook, Teams or SharePoint.
- **Content safety.** Text from Microsoft 365 or the model is escaped (no model-written markdown links or images). Only allow-listed Microsoft 365 links appear, and no image is loaded from content.
- **Time.** Times are always in the user's time zone. A date always has its weekday ("Thu 10 Dec, 15:00").
- **Accessibility.**
  - Warnings use text (⚠ plus words), never colour alone.
  - Every button says what it does ("Send to 2 people").
  - Icons are decorative only.
  - Lines are short.
- **Templates.** Card JSON lives in `cards/templates/` and is filled by builders. Builders take only stored data (a proposal, a briefing row, evidence metadata), never raw model output.
  - A value from a person or from Microsoft 365 may only fill a plain-text slot (a `TextRun` in a `RichTextBlock`, or an input's value) or button data, never a field that renders markdown. The builder refuses a template that breaks this.
  - Every card is checked before it's sent: version 1.5, at most 4 actions, known element types and verbs, no images, `Action.OpenUrl` only to allow-listed hosts, and under 28 KB. The Teams SDK's own card model doesn't check these.
  - Plain chat replies that repeat a person's words are sent as plain text, so markdown in them isn't rendered.
  - **Results, the briefing and questions** (built on 15 December 2026) are cards made from one "view" of the reply (`agent/views.py`), which the plain-text reply is drawn from too. The builder fills small parts from `cards/templates/view.json` one at a time, and only those filled parts may fill a card's body: a template value can't smuggle in an element. Titles and lines are `TextRun`s; each item is a `Container` whose `selectAction` opens its source, only when the link passes the allow-list. The plain-text reply keeps the same links and no others. A warning is a ⚠ in the words and the "Attention" colour. In the briefing, code warns about an outside sender using a colleague's or the company's name, replies that go to another domain, and an email with instructions for AI (shown by its subject, not summarised). A summary that names a day of the week the email doesn't is dropped too, so that email shows by its subject. Arabic replies set `rtl`.
  - A question ("Which Ahmed?") has a numbered button per person (`find.choose`). A click answers it, the results arrive as a new message, and the question card changes to "You chose 1." A click on an old or answered question only says so, and never starts a new request.
  - A card over the size limit falls back to the same reply as plain text, which is still safe.

## 6. Card designs

### 6.1 Email approval card (JSON)

Built only from the stored proposal. The example is a reply with one external recipient.

```json
{
  "type": "AdaptiveCard",
  "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "Send this reply?", "weight": "Bolder", "size": "Medium", "wrap": true },
    {
      "type": "Container",
      "style": "warning",
      "items": [
        { "type": "TextBlock", "text": "⚠ 1 external recipient: sarah.ali@partner.example", "wrap": true },
        { "type": "TextBlock", "text": "An email can't be unsent.", "isSubtle": true, "wrap": true }
      ]
    },
    {
      "type": "FactSet",
      "facts": [
        { "title": "To", "value": "Sarah Ali <sarah.ali@partner.example>" },
        { "title": "Cc", "value": "Omar Hassan <omar.hassan@democo.example>" },
        { "title": "Subject", "value": "RE: Revised delivery date" },
        { "title": "Replying to", "value": "Sarah Ali, Tue 8 Dec, 14:12" }
      ]
    },
    {
      "type": "Input.Text",
      "id": "body",
      "label": "Message",
      "isMultiline": true,
      "value": "Hi Sarah,\n\nThank you for the update. I confirm the revised delivery date of Thursday 17 December.\n\nBest regards,\nMariam"
    },
    {
      "type": "Input.ChoiceSet",
      "id": "removeRecipients",
      "label": "Remove recipients (optional)",
      "isMultiSelect": true,
      "style": "expanded",
      "choices": [ { "title": "Omar Hassan (Cc)", "value": "r2" } ]
    },
    {
      "type": "TextBlock",
      "text": "Saved in your Outlook Drafts. This request expires at 10:45.",
      "isSubtle": true,
      "size": "Small",
      "wrap": true
    }
  ],
  "actions": [
    {
      "type": "Action.Execute",
      "title": "Send to 2 people (1 external)",
      "verb": "approve",
      "style": "positive",
      "data": { "proposalId": "prop_7f3c2a" }
    },
    {
      "type": "Action.Execute",
      "title": "Don't send",
      "verb": "reject",
      "data": { "proposalId": "prop_7f3c2a" }
    }
  ]
}
```

On **Send**, the bot claims the proposal, the executor applies the edited text and any removed recipients, checks the draft hasn't changed in Outlook, and sends. The card is then replaced by: *"Sent ✓ 10:41 to Sarah Ali. [Open in Outlook]"*.

### 6.2 Answer with sources (JSON)

```json
{
  "type": "AdaptiveCard",
  "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "What you agreed with the client last week", "weight": "Bolder", "wrap": true },
    {
      "type": "TextBlock",
      "wrap": true,
      "text": "You agreed a 5% discount on orders over 200 units [1], and delivery moved to Thursday 17 December [2]. Payment terms stay at 30 days. The client asked to revisit them in January [1][3]."
    },
    { "type": "TextBlock", "text": "Sources", "weight": "Bolder", "spacing": "Medium" },
    {
      "type": "ColumnSet",
      "selectAction": { "type": "Action.OpenUrl", "url": "https://outlook.office.com/mail/" },
      "columns": [
        { "type": "Column", "width": "auto", "items": [ { "type": "TextBlock", "text": "[1]", "weight": "Bolder" } ] },
        {
          "type": "Column",
          "width": "stretch",
          "items": [
            { "type": "TextBlock", "text": "Email · RE: Q1 pricing", "wrap": true },
            { "type": "TextBlock", "text": "Khalid Nasser (client) · Wed 2 Dec", "isSubtle": true, "size": "Small", "spacing": "None" }
          ]
        }
      ]
    },
    {
      "type": "ColumnSet",
      "selectAction": { "type": "Action.OpenUrl", "url": "https://teams.microsoft.com/" },
      "columns": [
        { "type": "Column", "width": "auto", "items": [ { "type": "TextBlock", "text": "[2]", "weight": "Bolder" } ] },
        {
          "type": "Column",
          "width": "stretch",
          "items": [
            { "type": "TextBlock", "text": "Chat · Logistics team", "wrap": true },
            { "type": "TextBlock", "text": "Omar Hassan · Thu 3 Dec", "isSubtle": true, "size": "Small", "spacing": "None" }
          ]
        }
      ]
    },
    {
      "type": "ColumnSet",
      "selectAction": { "type": "Action.OpenUrl", "url": "https://yourcompany.sharepoint.com/" },
      "columns": [
        { "type": "Column", "width": "auto", "items": [ { "type": "TextBlock", "text": "[3]", "weight": "Bolder" } ] },
        {
          "type": "Column",
          "width": "stretch",
          "items": [
            { "type": "TextBlock", "text": "File · Client meeting notes.docx", "wrap": true },
            { "type": "TextBlock", "text": "You · edited Fri 4 Dec", "isSubtle": true, "size": "Small", "spacing": "None" }
          ]
        }
      ]
    }
  ],
  "actions": [
    { "type": "Action.Execute", "title": "Draft a follow-up email", "verb": "draftFromAnswer", "data": { "answerId": "a-102" } },
    { "type": "Action.Execute", "title": "👍", "verb": "feedback", "data": { "target": "a-102", "rating": 1 } },
    { "type": "Action.Execute", "title": "👎", "verb": "feedback", "data": { "target": "a-102", "rating": -1 } }
  ]
}
```

The real links are the `webLink` and `webUrl` values Graph returns for each source. The URLs above are placeholders.

### 6.3 Daily briefing (JSON)

The layout as designed. The built card (Phase 1 task 7) keeps it, but writes every line from Microsoft 365 as a `TextRun` in a `RichTextBlock` instead of a `TextBlock` or `FactSet`, which render markdown (section 5).

Since 22 December 2026 the emails section starts with the unread mail by folder, as Outlook counts it ("Unread mail: 6 in Inbox · 2 in Suppliers.", five folders at most and the rest added up), also when no email needs the user. An email from one of the user's own folders says which in its details line ("Today 07:05 · in Suppliers").

```json
{
  "type": "AdaptiveCard",
  "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "Good morning, Mariam · Wednesday 9 December", "weight": "Bolder", "size": "Medium", "wrap": true },
    { "type": "TextBlock", "text": "4 meetings · 5 emails need you · 2 follow-ups due", "isSubtle": true, "wrap": true },
    { "type": "TextBlock", "text": "Meetings", "weight": "Bolder", "spacing": "Medium" },
    {
      "type": "FactSet",
      "facts": [
        { "title": "09:30", "value": "Supplier review (Teams) · prep ready" },
        { "title": "11:00", "value": "Logistics weekly · ⚠ overlaps Budget call 11:30" },
        { "title": "11:30", "value": "Budget call (Ahmed Khan) · not answered yet" },
        { "title": "15:00", "value": "1:1 with Fatima" }
      ]
    },
    { "type": "TextBlock", "text": "Needs your reply", "weight": "Bolder", "spacing": "Medium" },
    {
      "type": "Container",
      "selectAction": { "type": "Action.OpenUrl", "url": "https://outlook.office.com/mail/" },
      "items": [
        { "type": "TextBlock", "text": "Khalid Nasser (client): asks for the revised PO total", "wrap": true },
        { "type": "TextBlock", "text": "Yesterday 17:40 · external", "isSubtle": true, "size": "Small", "spacing": "None" }
      ]
    },
    {
      "type": "Container",
      "selectAction": { "type": "Action.OpenUrl", "url": "https://outlook.office.com/mail/" },
      "items": [
        { "type": "TextBlock", "text": "Omar Hassan: needs approval for weekend overtime", "wrap": true },
        { "type": "TextBlock", "text": "Today 07:05", "isSubtle": true, "size": "Small", "spacing": "None" }
      ]
    },
    { "type": "TextBlock", "text": "Follow-ups due", "weight": "Bolder", "spacing": "Medium" },
    { "type": "TextBlock", "text": "• You promised Khalid the Q1 price list (due today)", "wrap": true },
    { "type": "TextBlock", "text": "• Waiting on Fatima for the invoice copy (asked Thursday)", "wrap": true }
  ],
  "actions": [
    { "type": "Action.Execute", "title": "Prep my 09:30", "verb": "meetingPrep", "data": { "eventRef": "e1" } },
    { "type": "Action.Execute", "title": "Show all follow-ups", "verb": "followups" },
    { "type": "Action.Execute", "title": "👍", "verb": "feedback", "data": { "target": "briefing-2026-12-09", "rating": 1 } },
    { "type": "Action.Execute", "title": "👎", "verb": "feedback", "data": { "target": "briefing-2026-12-09", "rating": -1 } }
  ]
}
```

### 6.4 Other cards (wireframes)

**Meeting prep**
```text
┌──────────────────────────────────────────────────────────────┐
│ Prep · Supplier review · Wed 9 Dec 09:30–10:00 (Teams)       │
│ With Khalid Nasser (client), Omar Hassan, Fatima · You lead  │
├──────────────────────────────────────────────────────────────┤
│ Purpose       Agree Q1 pricing and delivery dates [1]        │
│ Last time     5% discount over 200 units agreed [1]          │
│ Open items    • You owe: Q1 price list, due today [2]        │
│               • Waiting on Khalid: revised PO [3]            │
│ Ask about     • Payment terms from January [1]               │
│ Files         Q1 price list.xlsx [4]                         │
├──────────────────────────────────────────────────────────────┤
│ Sources  [1] Email  [2] Your email  [3] Chat  [4] File       │
│ [Join in Teams]  [Draft agenda email]  [👍] [👎]              │
└──────────────────────────────────────────────────────────────┘
```

**Find results**
```text
┌──────────────────────────────────────────────────────────────┐
│ 5 results for "latest proposal from Ahmed Khan"              │
│ 1  File   Warehouse expansion proposal v3.docx               │
│           Ahmed Khan · edited Mon 7 Dec            [Open]    │
│ 2  Email  RE: Proposal v3, comments                          │
│           Ahmed Khan · Mon 7 Dec                   [Open]    │
│ 3  Chat   Finance team: "v3 is in the shared folder"         │
│           Ahmed Khan · Mon 7 Dec                   [Open]    │
├──────────────────────────────────────────────────────────────┤
│ [Summarise result 1]  [Show 2 more]                          │
└──────────────────────────────────────────────────────────────┘
```

**Meeting change (reschedule)**
```text
┌──────────────────────────────────────────────────────────────┐
│ Move this meeting?                                           │
│ Logistics weekly (you organise)                              │
│ From   Tue 8 Dec 15:00–15:30                                 │
│ To     ( ) Thu 10 Dec 15:00–15:30   all 4 free               │
│        ( ) Thu 10 Dec 16:00–16:30   all 4 free               │
│ Applies to  (•) This occurrence only   ( ) Whole series      │
│ Attendees   Omar, Fatima, Yusuf: each gets an update         │
│ Note        [Moving to Thursday as discussed.            ]   │
├──────────────────────────────────────────────────────────────┤
│ [Move and notify 3 people]  [Other times]  [Don't move]      │
└──────────────────────────────────────────────────────────────┘
```

**Cancel a meeting** (organiser only)
```text
┌──────────────────────────────────────────────────────────────┐
│ Cancel this meeting?                                         │
│ ⚠ 6 attendees will get a cancellation. This can't be undone. │
│ Supplier review · Wed 9 Dec 09:30–10:00                      │
│ Applies to  (•) This occurrence only                         │
│             ( ) Entire series (12 remaining)                 │
│ Message     [Apologies, we'll find a new time next week. ]   │
├──────────────────────────────────────────────────────────────┤
│ [Cancel and notify 6 people]  [Keep the meeting]             │
└──────────────────────────────────────────────────────────────┘
```

**Respond to an invitation**
```text
┌──────────────────────────────────────────────────────────────┐
│ Budget call · Ahmed Khan · Wed 9 Dec 11:30–12:00             │
│ ⚠ Overlaps Logistics weekly (11:00–12:00)                    │
│ Response  (•) Accept   ( ) Tentative   ( ) Decline           │
│ [ ] Propose a new time  [Wed 9 Dec 14:00]  (organiser allows)│
│ Comment   [                                              ]   │
├──────────────────────────────────────────────────────────────┤
│ [Send response to Ahmed Khan]  [Not now]                     │
└──────────────────────────────────────────────────────────────┘
```

**Teams chat message**
```text
┌──────────────────────────────────────────────────────────────┐
│ Send in "Project Falcon" group chat (7 people)?              │
│ Message  [The truck arrives at 4 pm today at gate 2.     ]   │
├──────────────────────────────────────────────────────────────┤
│ [Send to 7 people]  [Don't send]                             │
└──────────────────────────────────────────────────────────────┘
```

**Task**
```text
┌──────────────────────────────────────────────────────────────┐
│ Create a To Do task?                                         │
│ Title  [Send Q1 price list to Khalid                     ]   │
│ Due    [Wed 9 Dec]        List  [Tasks ▾]                    │
│ From   your email to Khalid, Mon 7 Dec [1]                   │
├──────────────────────────────────────────────────────────────┤
│ [Create task]  [Not now]                                     │
└──────────────────────────────────────────────────────────────┘
```

**Follow-ups**
```text
┌──────────────────────────────────────────────────────────────┐
│ Your follow-ups                                              │
│ You promised (2)                                             │
│ • Q1 price list to Khalid · due today [1]                    │
│   [Done] [Snooze] [Draft it]                                 │
│ • Warehouse photos to Omar · due Fri [2]                     │
│   [Done] [Snooze]                                            │
│ Waiting on others (2)                                        │
│ • Revised PO from Khalid · asked Mon, no reply [3]           │
│   [Draft a nudge] [Dismiss]                                  │
│ • Invoice copy from Fatima · asked Thu, no reply [4]         │
│   [Draft a nudge] [Dismiss]                                  │
└──────────────────────────────────────────────────────────────┘
```

**Sign-in**
```text
┌──────────────────────────────────────────────────────────────┐
│ Sign in to Microsoft 365                                     │
│ I need you to sign in once on this PC to read your mail,     │
│ calendar, files and chats. I only see what you can see.      │
│ [Sign in]  (opens the browser on this PC)                    │
│ [I've signed in]                                             │
│ This link works once and expires in 10 minutes.              │
└──────────────────────────────────────────────────────────────┘
```

Built in Phase 1, in English and Arabic. **I've signed in** replaces the card in place: with "You're signed in as …" once the sign-in is done, or with the same card and "I can't see a sign-in yet" before then. The link is the only `http://localhost` link a card may carry (06 §5 rules), and only to `/auth/login` with its link code.

**Error and empty states**
```text
Model unavailable   "The local AI model isn't running, so I can't write answers right now.
                     Here are the search results I found." [results]
Signed out          "Your Microsoft 365 sign-in has expired." [Sign in]
Not found           "I couldn't find anything about that in your mail, files or chats from last week.
                     Try other words, or a longer time range." [Search the last month]
Nothing urgent      "Nothing needs you right now. 3 meetings today, the first at 10:00."
Expired approval    "That request expired, so nothing was sent. Ask me again when you're ready."
Draft blocked       "I didn't offer that draft: it contained a link (or an email address) that didn't
                     come from you, probably copied from the email you're answering. Nothing was
                     created or sent." [Try again] [I'll write it myself]
```

A blocked draft never reaches an approval card (the draft check, [05 §5](05-security-governance.md#5-prompt-injection-defences) layer 6). The message names what was found but doesn't repeat the link or address, so a phishing link is never shown in Teams. To include a link or address on purpose, the user types it in their request.

## 7. Citations, AI labels and feedback

- **Citations.**
  - **In the Playground (Phases 0–3):** citations appear as numbered markers in the text, plus a **Sources** section on the card.
  - **In real Teams (Phase 4):** plain-text answers can also use the Teams SDK's native citations (hover cards) and the "AI generated" label. Cards keep their own Sources section.
- **Order and links.** Sources are numbered in the order they're cited. Each shows its type, title, author or sender, and date. The link comes from Graph metadata only.
- **Feedback.**
  - Every answer, briefing and prep card has 👍/👎. In Phase 4 this switches to Teams' native feedback buttons where they're available.
  - A 👎 opens a short fixed list: wrong source, missed something, wrong language, too slow, other. **Not built yet:** Phase 1 stores the rating alone.
  - Only the rating, the reason code and what it was for (`briefing:` and the date, or `results:` and a random reference) are stored, never content. The click shows "Thanks" and leaves the card as it was.

## 8. Commands and prompt starters

| Say | Result |
|---|---|
| `help` | What the assistant can do, with example prompts. In Phase 1 the help card says what works now (brief me, find) and what comes next |
| `brief me`, `good morning` | Today's briefing |
| `yesterday's meetings`, `what's on tomorrow?` | Until meeting prep: "For now I can only show today's briefing", rather than today's card for another day's question |
| `prep my next meeting`, `prepare me for tomorrow` | Meeting prep cards |
| `find …` | Results card (plain text until Phase 1 task 7) |
| `follow-ups`, `what did I promise`, `who hasn't replied` | Follow-ups card |
| `settings` | Language, tone, briefing time |
| `what do you remember about me`, `forget …` | Memory list or deletion |
| `wipe my cache` | Deletes all cached content (asks for confirmation) |
| `sign in`, `sign out` | Sign-in card, or tokens removed |

In real Teams, the manifest's prompt starters show: "Brief me", "Prepare me for my next meeting", "What did I promise this week?" and "Find the latest file from…".

## 9. Language and layout

- **Language.**
  - The assistant replies in the language of the user's message. A user preference can fix it.
  - Mixed messages get a reply in the main language.
  - Names, file titles and email subjects are shown as they are.
- **Arabic layout.**
  - Arabic cards set `"rtl": true` on the card.
  - Dates and numbers follow the user's locale, and times use the 24-hour clock unless the user's mailbox settings say otherwise.
  - `rtl` renders correctly in Agents Playground (checked in Phase 0 with the Arabic help card). Real Teams is checked in Phase 4.
- **Tone.** Short, polite and direct. Drafts follow the user's tone preference (neutral by default).
