# Frontend guide: SMS and WhatsApp

This completes the SMS and WhatsApp part of requirements 6, 9 and 15 (see `frontend-safe-items.md` for the email part). Two related guides:

- `frontend-automations.md`: Settings › Automations (requirement 1) and SMS / WhatsApp in the automatic payment reminders.
- This guide also covers **saved texts** (§8) and **delivery reports** (§9).

- **SMS** goes through Easy Service.
- **WhatsApp** goes through Branding Beam.

The backend sends both; the frontend only calls the CRM API below and never talks to the providers. Paths start with `/api/`. Every call needs the usual `X-Workspace` header.

## In short

| Screen | Call |
|---|---|
| Show or hide the SMS / WhatsApp buttons | `GET /api/messages/channels/` |
| One lead (sheet, side panel, row menu) | `POST /api/leads/{id}/send-message/` |
| Many people (Leads, Students, Batch sheet, Dues, Certificates, OTJ, Interested) | `POST /api/leads/bulk-message/` (check first with `dry_run: true`) |
| Progress of a bulk send, and Stop | `GET /api/message-batches/{id}/`, `POST /api/message-batches/{id}/cancel/` |
| What was sent | `GET /api/messages/?lead=…` and the lead timeline (kind `message`) |
| Saved texts (pick one in the composer, manage them) | `GET/POST/PATCH/DELETE /api/message-templates/` |

**Bulk sends are slow on purpose.** Messages go one at a time, with a random pause of **20 to 60 seconds** between two of them, so the sending number isn't flagged as spam or banned. The sender can change the pause when sending, but **never below 10 seconds** (SMS and WhatsApp alike). The first person gets it at once; each next person after the pause. Example: 5 people with a 30 s pause get it at 0, 30, 60, 90 and 120 s. 100 people take about an hour. The send runs on the server, so the user can close the page; show progress instead of a spinner.

---

## 1. Which channels to show

```
GET /api/messages/channels/
200 {
  "sms":      { "ready": true,  "can_send": true,  "max_length": 1000 },
  "whatsapp": { "ready": true,  "can_send": false, "max_length": 4000 },
  "bulk_limit": 200,
  "gap": { "default_min": 20, "default_max": 60, "floor": 10, "limit": 600 },
  "delivery_reports": false
}
```

- `ready`: the channel is set up: it has an endpoint and an API key, saved by an admin on Settings › SMS and WhatsApp or else from the server's `.env` (see `frontend-messaging-settings.md`). When false, **hide** the channel's buttons.
- `can_send`: the user has the right: `lead.send_sms` or `lead.send_whatsapp`. Staff have every right. When false, hide the buttons too, or show them disabled with the tooltip "You don't have the right to send SMS".
- `delivery_reports`: true when the server accepts delivery reports from the providers (§9). When false, don't show "Delivered" / "Read" columns at all.
- Call it once after sign-in (or with the user's rights) and cache it, e.g. a `useMessageChannels()` hook with a long stale time.

**Rights:** two rights, "Can send SMS to leads" and "Can send WhatsApp messages to leads", are now on Settings › Roles (`GET /api/permissions/` lists them under the **message** content type). No role has them yet; an admin gives them to the roles that should send. They cost money. Saved texts and automations have their own rights (§8 and `frontend-automations.md`).

---

## 2. Writing the message

- The text is **plain text**: no HTML, no bold.
- It uses the **same variables as emails**, written `{{first_name}}`. List them with the existing `GET /api/email-templates/variables/` and reuse the variable picker from `email-composer.tsx`. Each person gets their own filled text.
- Unknown variables are refused: `400 {"text": ["Unknown variable: {{nickname}}."]}`.
- **One brace is refused too:** `{first_name}` would go out exactly like that, so `400 {"text": ["Write variables with two braces each side: {{first_name}}."]}`. Insert variables with the picker so this rarely happens.
- **Length:** at most `max_length` characters (SMS 1000, WhatsApp 4000), counted before variables are filled. Show a counter.
- **SMS parts:** one SMS holds 160 plain English characters (153 each when split), but only 70 when the text has Nepali or other non-English characters (67 each). Show "≈ 2 SMS" under the box, using `sms_parts` from the check (section 4) or the same rule in the browser. Each part is charged.
- WhatsApp has no parts.

Suggested composer: a `MessageComposer` dialog with:
- a channel switch (SMS | WhatsApp), only the channels that are ready and allowed;
- a "Saved texts" picker (§8) that fills the textarea; send its id as `template` so it's counted as used;
- a textarea with the variable picker;
- the counter and SMS parts.

For bulk, also:
- the **pause** fields "Wait between messages: [20] to [60] seconds";
- the estimate ("About 40 minutes for 61 people");
- the check summary.

---

## 3. One lead

```
POST /api/leads/{id}/send-message/
{ "channel": "sms", "text": "Hi {{first_name}}, your class starts tomorrow.", "to": "", "template": 4 }
201 {
  "id": 51, "channel": "sms", "channel_display": "SMS",
  "status": "queued", "status_display": "Waiting",
  "source": "manual", "source_display": "Sent by hand",
  "to_phone": "9800000001", "text": "Hi Sita, your class starts tomorrow.",
  "error": "", "response": null,
  "provider_id": "", "parts": null, "cost": null,
  "delivery": "", "delivery_display": "No report", "delivered_at": null, "read_at": null,
  "lead": 812, "lead_name": "Sita Sharma", "batch": null,
  "created_by": 3, "created_by_name": "Ram Thapa", "created_at": "…", "sent_at": null
}
```

`template` (optional, also on bulk) is the saved text the message started from; it only counts the use. The text sent is always `text`.

- **The number:**
  - By default it's the lead's phone, else its second phone, else its first contact person's (B2B), whichever works for the channel.
  - `to` (optional) sends to a typed number instead. SMS needs a Nepal mobile number (98…/97…; +977 is fine). WhatsApp also takes another country's number written with `+` and its country code.
- **It goes at once**, a second or two after the reply. The reply's `status` is still `queued`. To show the result, refetch the lead timeline (or `GET /api/messages/?lead={id}`) after about 3 seconds, or when the user opens the history.
- **Errors (400):**
  - `{"to": ["No Nepal mobile number on this lead. Type one."]}`: show a number field;
  - `{"to": ["Enter a Nepal mobile number (98…)."]}`;
  - `{"text": [...]}`: empty, too long, or an unknown variable;
  - `{"channel": ["SMS isn't set up on the server."]}`.
- **403** without the right.

Where: add "Send SMS" and "Send WhatsApp" next to "Send email" on the lead sheet / side panel and the row "…" menu. Keep the existing `wa.me` link button too: it opens the user's own WhatsApp, which is a different thing.

---

## 4. Many people (bulk)

> **New:** numbers typed in besides the people picked (`extra_numbers`), the people skipped and the source (`bulk` / `reminder`) kept with each send, and the history of past sends. See `frontend-send-extras-and-history.md`.

### 4.1 Check while writing (`dry_run`)

```
POST /api/leads/bulk-message/
{ "channel": "sms", "text": "Hi {{first_name}}", "enrollments": [101, 102, 103], "dry_run": true,
  "gap_min": 20, "gap_max": 60 }
200 {
  "channel": "sms", "ready": true,
  "sending": 2,
  "no_phone": [ { "id": 77, "name": "Hari KC" } ],
  "no_lead":  [ { "id": 9, "name": "Walk-in student" } ],
  "missing":  [ { "key": "course", "label": "Course", "leads": 1 } ],
  "sms_parts": 1,
  "gap": { "min": 20, "max": 60 },
  "estimated_seconds": 40
}
```

- **Who:** `leads`, `students` and `enrollments` work exactly like bulk email. A student or enrollment means its lead, someone picked twice gets one message, and at most **200 people** in all. Use the same ids as the Email bar on each list (see `frontend-safe-items.md` §15).
- **The check:**
  - `text` may be empty during a check;
  - `no_phone`: leads with no number for this channel; they will be skipped;
  - `no_lead`: students with no lead, also skipped;
  - `missing`: how many people have a blank value for a variable used;
  - `sms_parts`: the most SMS one person's message takes (`null` for WhatsApp).
- **The estimate:** `estimated_seconds` is the time for everyone, with one average pause between two messages. Show it as minutes or hours.
- Run the check as the user types (debounced), like the bulk email check.

### 4.2 Send

Same body with `dry_run: false` (or left out):

```
201 {
  "batch": { …see 4.3… },
  "queued": 2,
  "skipped": [ { "id": 77, "name": "Hari KC", "reason": "No Nepal mobile number" },
               { "id": 9, "name": "Walk-in student", "reason": "No lead", "student": true } ],
  "estimated_seconds": 40
}
```

- **The first message goes at once.** Each next one goes after a random pause between `gap_min` and `gap_max` seconds.
- **Pause:**
  - both are optional; the defaults are 20 and 60;
  - each must be **10** (`gap.floor`) to 600 (`gap.limit`), and `gap_max` ≥ `gap_min`. Set the inputs' `min` to 10 and show "At least 10 seconds, so the number isn't banned";
  - otherwise the reply is `400 {"gap_max": [...]}` or `400 {"gap_min": [...]}`.
  - Let the user change them in an "Advanced" part of the dialog, filled with the defaults from `/messages/channels/`. Say why: "A pause keeps the number from being flagged as spam".
- **Nobody with a number:** `400 {"detail": "Nobody picked has a number for SMS.", "skipped": [...]}`.
- **After sending:**
  - close the dialog, clear the ticks;
  - toast "Sending SMS to 61 people, about 40 minutes. 2 skipped" with links "See progress" and "See who" (the `skipped` list).

### 4.3 Progress and Stop

```
GET /api/message-batches/{id}/
200 {
  "id": 4, "channel": "whatsapp", "channel_display": "WhatsApp",
  "status": "running", "status_display": "Sending",          // running | done | cancelled
  "text": "Hi {{first_name}}", "gap_min": 20, "gap_max": 60,
  "next_send_at": "2027-01-04T05:12:40Z",                     // null when finished
  "counts": { "total": 61, "queued": 40, "sending": 0, "sent": 20, "failed": 1, "cancelled": 0,
              "delivered": 15, "read": 6 },   // delivered includes read; both 0 without reports (§9)
  "seconds_left": 1640,
  "can_cancel": true,
  "created_by": 3, "created_by_name": "Ram Thapa", "created_at": "…", "finished_at": null
}
```

- **The list:** `GET /api/message-batches/` (paged, newest first), filters `?mine=true`, `?status=running`, `?channel=sms`. It needs `lead.view_lead`.
- **Progress view:**
  - show a progress bar (`sent + failed + cancelled` of `total`), the counts, and "Next in 0:35" from `next_send_at`;
  - poll every 10 seconds while `status` is `running`.
  - A small "Sending…" chip in the header for the user's running batches (`?mine=true&status=running`) works well.
- **Who got it:** `GET /api/messages/?batch={id}&page_size=100`, filter `status=failed` to list the failures with their `error`.
- **Stop:** `POST /api/message-batches/{id}/cancel/` → `200 {"cancelled": 40, "batch": {...}}`.
  - Messages not sent yet become `cancelled`; those already sent stay sent.
  - Only who started it, an admin, or a role with "Stop anyone’s send" (`lead.change_messagebatch`, see `frontend-permissions.md`) may stop it (`can_cancel`); others get 403.
  - Ask "Stop sending? 40 people won't get it."

---

## 5. What was sent

- **List:** `GET /api/messages/`, paged, newest first. Filters: `lead`, `batch`, `channel` (`sms` | `whatsapp`), `status`, `source`, `delivery`, `created_by`. Rows are as in section 3.
- **Statuses:**
  - `queued` "Waiting";
  - `sending` "Sending";
  - `sent` "Sent";
  - `failed` "Not sent": show `error`, e.g. "Refused (402): Low balance" or "The provider didn't answer in time. It may still have been sent.";
  - `cancelled` "Cancelled".
- **`source`**: where it came from: `manual` "Sent by hand", `bulk` "Bulk send", `automation` "Automation", `reminder` "Payment reminder". Automatic ones have `created_by` = whoever logged the call (automation) or `null` (reminder). Filter with `?source=automation` etc.
- **SMS `parts` and `cost`:** how many SMS it took and what Easy Service charged (e.g. `1`, `"0.60"`), filled once sent. `null` for WhatsApp.
- **`delivery`**: see §9.
- **`response`** is the provider's raw answer. Show it only in a "Details" popover, for checking.
- **Lead timeline** (`GET /api/leads/{id}/timeline/`):
  - new kind **`message`**, with titles like "SMS sent", "WhatsApp not sent", "SMS waiting" and "WhatsApp cancelled"; once a delivery report arrives, a sent message's title becomes "SMS delivered", "WhatsApp read" or "WhatsApp not delivered";
  - `detail` is the text (first 200 characters) · "To 9800000001" · where it came from when not sent by hand ("Automation", "Payment reminder", "Bulk send") · the error when not sent;
  - items carry `message` (the id) and `channel` (`sms` | `whatsapp`); these two keys are `null` on every other kind;
  - add a "Messages" chip to the timeline's kind filter, and SMS / WhatsApp icons.

"Sent" means the provider accepted it. Whether it reached the phone comes later, from a delivery report (§9), when the providers send them.

---

## 6. Where to add the buttons

Next to every existing **Email** button and bulk bar:

| Place | One / many | Send |
|---|---|---|
| Lead sheet, side panel, row "…" menu | one | `send-message` |
| Leads list bulk bar | many | `leads` |
| Students list bulk bar | many | `students` |
| Batch sheet bulk bar (every section) | many | `enrollments` |
| Dues: student ticks bar ("Send reminder" stays email) | many | `enrollments` |
| Certificates lists | many | `enrollments` |
| OTJ members | many | `leads` |
| Batch "Interested" list (requirement 21), Physical counselling list (28) | many | `leads` |

Show each button only when its channel is `ready` and `can_send` (section 1). On Dues, the SMS / WhatsApp text is written by the user. The amount due isn't a lead variable, so it can't be filled in per student here; the **automatic** payment reminder SMS / WhatsApp does fill it (`frontend-automations.md` §B).

## 7. Not included yet

- **Scheduling a send for later.**
- **A "Send reminder now" by SMS / WhatsApp** with the amount due filled in (the Dues "Send reminder" stays email; the automatic reminders do send SMS / WhatsApp).
- **Asking the providers for a message's state.** Delivery reports only arrive if the provider pushes them (§9).

---

## 8. Saved texts (message templates)

Reusable SMS / WhatsApp texts, like saved emails but plain text.

```
GET /api/message-templates/?channel=sms&search=fee      // no pages; most used first
200 [ {
  "id": 4, "name": "Fee reminder", "channel": "sms", "channel_display": "SMS",
  "text": "Hi {{first_name}}, please clear your dues today.",
  "sms_parts": 1,                         // null for WhatsApp-only texts
  "use_count": 12, "last_used_at": "…",
  "created_by_name": "Ram Thapa", "updated_by_name": "Ram Thapa", "created_at": "…", "updated_at": "…"
} ]

POST  /api/message-templates/  { "name": "Fee reminder", "channel": "sms", "text": "…" }   → 201
PATCH /api/message-templates/4/ { "text": "…" }                                           → 200
DELETE /api/message-templates/4/                                                          → 204
```

- `channel`: `"sms"`, `"whatsapp"` or `""` (both). `?channel=sms` returns the SMS ones **and** those for both.
- **Reading** is open to everyone signed in (the composer needs it). **Saving, changing, deleting** need "Can add / change / delete message template" (Settings › Roles); staff can always.
- **Checks (400):**
  - `{"name": ["A saved text with this name already exists."]}` (case and spaces ignored);
  - `{"text": [...]}`, the same checks as sending: empty, too long for the channel (for both, the SMS limit, 1000), unknown variable, one brace.
- **In the composer:** a picker above the textarea, filtered by the selected channel. Picking fills the textarea (the user may still edit), and remember the id to send as `template`. A "Save as text" link saves what's typed (needs the add right).
- **Managing them:** a "Saved texts" tab next to Email templates, with a list, edit and delete.

## 9. Delivery reports

The server can now take delivery reports pushed by the providers, and keeps on each message whether it was **delivered** or **read**.

- **Message fields:** `delivery` is `""` "No report", `"delivered"` "Delivered", `"read"` "Read" (WhatsApp blue ticks) or `"failed"` "Not delivered". `delivered_at` and `read_at` are when it was reported. They only move forward: a late "delivered" never undoes "read".
- **Show it** only when `GET /api/messages/channels/` says `delivery_reports: true`:
  - a tick icon on each sent message (one grey: sent; two grey: delivered; two blue: read; red: not delivered);
  - delivered / read counts in the bulk progress view (`counts.delivered`, `counts.read`);
  - the timeline title already changes on its own (§5).
- Reports arrive later, minutes or hours after sending. Refetch when the user opens the history; no polling needed.
- **Until the providers send reports, every message stays "No report".** Neither provider has told us their report format yet; see the backend notes below.

## Checklist

- [ ] `useMessageChannels()`; hide channels that aren't `ready` or allowed.
- [ ] `MessageComposer`: channel switch, saved-text picker, plain textarea, variable picker, counter, SMS parts.
- [ ] One lead: "Send SMS" / "Send WhatsApp" on the lead sheet, side panel and row menu; typed number when the lead has none.
- [ ] Bulk: the same bars as Email (section 6), with the check (`dry_run`), the pause fields, the estimate and the skipped list.
- [ ] Progress: batch view with polling, "Next in …", the failures list and Stop; "Sending…" chip for my running batches.
- [ ] Timeline: kind `message`, icons, filter chip; delivered / read titles.
- [ ] Saved texts: picker in the composer (`template` id sent), "Saved texts" settings tab.
- [ ] Delivery ticks and counts, only when `delivery_reports` is true.
- [ ] Source label ("Automation", "Payment reminder") on messages.

## Backend notes (for whoever runs the server)

- **Settings, in `.env`:**
  - SMS: `EASY_SERVICE_SMS_ENDPOINT`, `EASY_SERVICE_SMS_X_API_KEY`, `NT_SENDER_ID`, `NCELL_SENDER_ID`;
  - WhatsApp: `BRANDING_BEAM_ENDPOINT`, `BRANDING_BEAM_X_API_KEY`;
  - optional: `BRANDING_BEAM_DELAY_MS`, Branding Beam's "typing" pause, default 1500.
  - A channel with a blank endpoint or key is off.
  - Restart the web, celery and celery_beat containers after changing them.
- **The API key** is sent in an `X-API-KEY` header to both providers.
- **SMS body:** `{to: [number], text, sender_id: {NT, Ncell}, message_type: "plain"}`.
- **WhatsApp body:** `{to: "+977…", text, delay}`.
- **Pacing:** the bulk pause is done by the Celery worker. One message is sent, then the task schedules itself again after the random pause. If the worker restarts mid-send, a beat job every 5 minutes carries on. A message caught mid-send by the restart is marked not sent, with a note.
- **Provider answers used:** Easy Service's `batch_id` (kept as `provider_id`), `pages` (`parts`), `cost`, and `failed_numbers`: a number listed there makes the message **not sent** ("The provider couldn't send to this number."). Branding Beam's `providerMsgId` (or `raw.key.id`) is kept as `provider_id`.
- **Delivery report address:** set `MESSAGE_WEBHOOK_TOKEN` in `.env` to a long random secret, restart, and give each provider:
  - Easy Service: `https://<api host>/api/message-reports/sms/?token=<secret>`
  - Branding Beam: `https://<api host>/api/message-reports/whatsapp/?token=<secret>`
  - It takes POST (JSON or form) or GET (query string). A wrong token gets 403; with no token set, 404.
  - Every report is kept as it came in Django admin › **Message events**, matched to a message or not. The usual formats are read (Evolution API's `messages.update`, which Branding Beam's answers look like, and flat `{id/batch_id, status}` reports). If a provider's reports show up there unmatched or with an unknown state, send one sample and the mapping is a small change in `apps/lead/message_reports.py`.
  - Locally the providers can't reach `localhost`; use a tunnel (e.g. ngrok) to try it, or post a sample report yourself.
- **Migrations:** `lead` 0083 (messages and message batches) and 0084 (saved texts, automations, delivery fields, reminder channels). 0084 also fills `provider_id`, `parts` and `cost` on messages already sent, from their kept answers.
