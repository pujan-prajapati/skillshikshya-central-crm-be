# Frontend guide: extra recipients on bulk sends, and the history of past sends

Backend branch: `feat/requirements-unblocked`. This adds to `frontend-safe-items.md` §15 (bulk email) and `frontend-sms-whatsapp.md` §4 (bulk SMS / WhatsApp).

1. **Extra recipients.** When students are ticked on the batch sheet (or any other list) and someone sends an Email, SMS or WhatsApp, the dialog gets one more field. In it the user types other addresses or numbers, separated by commas, and they get the same message.
2. **History of past sends.** The live progress of an SMS / WhatsApp send can stay viewable after it ends, as a list of past sends. Email gets the same.

---

## 1. Extra recipients

### 1.1 The field

| Dialog | Field to send | What to type | Placeholder |
|---|---|---|---|
| Bulk Email | `extra_emails` | email addresses | "Also send to: boss@company.com, hr@company.com" |
| Bulk SMS | `extra_numbers` | Nepal mobile numbers (98…, 97…) | "Also send to: 9800000001, 9800000002" |
| Bulk WhatsApp | `extra_numbers` | Nepal mobiles, or other countries' numbers with `+` in front | "Also send to: 9801234567, +61 412 345 678" |

- **Format:**
  - Send the text **as typed**, as one string; the server splits it.
  - Emails may be separated by commas, semicolons, spaces or new lines. Numbers may be separated by commas, semicolons or new lines (spaces are allowed inside a number).
  - A list of strings works too: `["a@x.com", "b@y.com"]`.
- **Limit:** at most **50** typed in, on top of the 200 people picked.
- **Duplicates:** an address or number typed twice, or one that belongs to someone already picked, gets the message only once.
- **No one ticked:** typed recipients alone are enough. The dialog may send with no one ticked.
- **Variables:** a typed recipient has no lead, so the lead's variables come out blank: first name, course, counselor and so on. "Hi {{first_name}}," becomes "Hi,". Only `{{my_name}}`, `{{my_phone}}`, `{{my_email}}` and `{{today}}` are filled.

### 1.2 Checking while typing (`dry_run`)

Send the field with the usual `dry_run: true` check. The reply gains one block.

**Email:**

```
POST /api/leads/bulk-email/
{ "enrollments": [101, 102], "subject": "Hello {{first_name}}", "body": "<p>…</p>",
  "extra_emails": "boss@office.com, not-an-email, hr@office.com", "dry_run": true }

200 {
  "sending": 4,                         // people with an address + typed addresses
  "no_email": [...], "missing": [...], "no_lead": [...],
  "extra_emails": {
    "sending": ["boss@office.com", "hr@office.com"],   // will get it (lower case)
    "already_picked": 0,                // typed but already one of the people picked
    "invalid": ["not-an-email"],        // not an email address: fix before sending
    "blank": ["First name"]             // variables that will be blank for the typed ones
  }
}
```

**SMS / WhatsApp:** the same, with `extra_numbers` instead:

```
POST /api/leads/bulk-message/
{ "channel": "whatsapp", "text": "Hi {{first_name}}", "enrollments": [101, 102],
  "extra_numbers": "9801234567, 12345", "dry_run": true }

200 { …as before…, "sending": 3,
      "extra_numbers": { "sending": ["+9779801234567"], "already_picked": 0,
                         "invalid": ["12345"], "blank": ["First name"] } }
```

`sending` is shown as the server will send it: SMS numbers as 10 digits, WhatsApp numbers as `+977…`.

**Show under the field:**
- "2 extra will get it."
- The invalid ones, in red: "Not valid: not-an-email."
- When `already_picked` > 0: "1 is already picked."
- When `blank` isn't empty: "For typed-in recipients, First name will be blank."

Keep Send disabled while `invalid` isn't empty.

### 1.3 Sending

Send the same field with the real send (no `dry_run`).

- **A bad entry refuses the whole send** with 400, and nothing goes:
  - `{"extra_emails": ["Not a valid email address: not-an-email."]}`
  - `{"extra_numbers": ["Not a valid phone number: 12345."]}`
  - more than 50 typed in: `{"extra_emails": ["At most 50 extra email addresses at a time."]}` (or `extra_numbers`).
- **No one ticked and nothing typed:** 400 `{"leads": ["Pick at least one person, or type an email address."]}` (for SMS/WhatsApp, "…or type a number.").
- **The reply's counts include the typed ones:** `queued` for SMS/WhatsApp, `sent` for email.
- **Where typed recipients show:**
  - in the send's history (§2), marked as typed in;
  - not on any lead's timeline, since they aren't leads.

---

## 2. History of past sends

### 2.1 SMS / WhatsApp

Every send is kept, running or finished.

```
GET /api/message-batches/                     newest first, paged
    ?mine=true                                only the ones I started
    ?status=running|done|cancelled
    ?channel=sms|whatsapp
    ?source=bulk|reminder                     (new) by hand / the daily payment reminders
GET /api/message-batches/{id}/                one send
GET /api/messages/?batch={id}&page_size=100   who got it; add &status=queued|sent|failed|cancelled
```

Each send now also has:

```json
{
  "source": "bulk", "source_display": "Bulk send",        // or "reminder" / "Payment reminder"
  "skipped": [
    { "id": 77, "name": "Hari KC", "reason": "No Nepal mobile number" },
    { "id": 9, "name": "Walk-in student", "reason": "No lead", "student": true }
  ]
}
```

- **`skipped`** lists the people picked who got nothing. It is kept with the send, so the history shows it too.
- **A typed-in number** is a message with `lead: null` (`lead_name: null`). Show its `to_phone` and a "Typed in" badge.
- **Statuses** (`status_display`): Waiting (`queued`), Sending, Sent, Not sent (`failed`, with `error`), Cancelled.
- **Right:** `lead.view_lead`, as before.

### 2.2 Email (new)

Each bulk email is now kept as one send.

The bulk email reply gains `batch`:

```
POST /api/leads/bulk-email/  →  201
{
  "sent": 3,
  "skipped": [ { "id": 77, "name": "Hari KC", "reason": "No email address" } ],
  "batch": {
    "id": 12, "subject": "Hello {{first_name}}", "body": "<p>…</p>",
    "template": 4, "template_name": "Class reminder",
    "status": "sending", "status_display": "Sending",     // sending | done
    "counts": { "total": 3, "queued": 3, "sent": 0, "failed": 0, "not_sent": 0, "typed_in": 1 },
    "extra_emails": ["boss@office.com"],
    "skipped": [ …same as above… ],
    "created_by": 3, "created_by_name": "Ram Thapa",
    "created_at": "…", "finished_at": null              // when the last email went
  }
}
```

`batch` is `null` when nobody had an address (`sent: 0`).

```
GET /api/email-batches/                       newest first, paged; ?mine=true, ?created_by=3
GET /api/email-batches/{id}/                  one send, with counts
GET /api/email-batches/{id}/emails/           who got it, paged; ?status=queued|sent|failed|skipped
```

Each email row:

```json
{ "id": 501, "to_email": "sita@example.com", "lead": 88, "lead_name": "Sita Sharma",
  "typed_in": false, "status": "sent", "status_display": "Sent", "error": "",
  "subject": "Hello Sita", "created_at": "…", "sent_at": "…" }
```

**Statuses:**
- **Waiting** (`queued`): the mail server hasn't taken it yet.
- **Sent.**
- **Failed:** with `error`, for example the server refused it.
- **Not sent** (`skipped`): emails were switched off for that workspace.

In `counts`, `not_sent` counts the `skipped` ones.

Emails go out within seconds, with no pause between them, so a send is "Sending" only briefly. Poll `GET /api/email-batches/{id}/` every few seconds while `status` is `sending`.

**Right:** `lead.view_lead`, like the SMS/WhatsApp history.

### 2.3 Where to show it

- **After a send:** keep today's progress panel. When the send ends, don't throw it away: say "Done: 58 sent, 2 not sent, 1 skipped", with "See who".
- **"Sends" page** (or a tab next to Email templates), with one list and a channel filter: Email / SMS / WhatsApp / All.
  - Load `GET /api/email-batches/` and `GET /api/message-batches/` and merge them by `created_at`, or show them as two tabs.
  - **Row:** channel icon, the subject or the first line of the text, who sent it and when, a status chip, and counts such as "58 sent · 2 failed · 1 skipped".
  - Offer a "Mine only" toggle (`?mine=true`). For SMS/WhatsApp, also a "Payment reminders" toggle (`?source=reminder`).
- **Opening a send:**
  - the message as written (`text`, or `subject` and `body`);
  - the counts;
  - tabs **Sent / Waiting / Failed / Skipped**:
    - the first three come from the messages or emails list with `?status=`;
    - Skipped comes from `skipped` on the send itself.
  - Each row shows the name, or "Typed in" with the address or number, then the status and the error. A row with a lead opens that lead.
- **The header "Sending…" chip** can link to this page.

---

## Checklist

- [ ] Bulk Email dialog: "Also send to" field, sent as `extra_emails`. Check it while typing and show sending, already picked, invalid and blank. Keep Send disabled while anything is invalid.
- [ ] Bulk SMS / WhatsApp dialog: the same with `extra_numbers`, with the placeholder for the channel.
- [ ] Allow sending with only typed recipients.
- [ ] After a send: keep the result panel when it ends, with "See who".
- [ ] Sends page: email and SMS/WhatsApp history with filters (channel, mine, reminders), and a detail view with Sent / Waiting / Failed / Skipped tabs.
- [ ] Rows with `lead: null` / `typed_in: true` show "Typed in" and the address or number.

## Backend notes

- New model `lead.EmailBatch` (`lead_email_batches`) and `EmailLog.batch`.
- `MessageBatch` gains `source` and `skipped`. The migration marks old payment-reminder sends as `reminder`.
- Migrations: `lead 0086_email_batches`, `global_config 0018_emaillog_batch`.
- Code: `apps/lead/send_history.py` (email sends list), `lead_mail.read_emails` / `messaging.read_numbers`, tests in `apps/lead/test_send_extras.py`.
- The sends lists are now always newest first. Before, counting the rows could lose the order.
