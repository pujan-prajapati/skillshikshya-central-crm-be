# Frontend guide: Automations and SMS / WhatsApp payment reminders

Two automatic features built on SMS and WhatsApp (see `frontend-sms-whatsapp.md` for sending by hand, saved texts and delivery reports):

- **A. Automations** (requirement 1): "When a call ends with this action or outcome, do these steps." Staff set them up in Settings › Automations.
- **B. Payment reminders by SMS / WhatsApp**: the daily payment reminder can now also go by SMS and WhatsApp, set on the existing Payment reminder page.

Paths start with `/api/`. Every call needs the usual `X-Workspace` header; automations belong to one workspace.

---

## A. Automations

### A.1 What an automation is

- **When**, one of:
  - `trigger: "action"`: an **action** is picked (Settings › Actions, e.g. "Seems interested");
  - `trigger: "status"`: the call's **outcome** is a status (e.g. "Switched off", "Busy"). This lets "Switched off" work while it is still a status.
- **Then:** a list of **steps**, done in order (1 to 10):

| `type` | Fields | What it does |
|---|---|---|
| `followup` | `days` (0–90) and optional `time` `"HH:MM"`, **or** `hours` (1–72); `purpose`; `assign_to` `"counselor"` \| `"caller"` | Adds a follow-up. `days` with no time = any time that day (like a day chip with no time). `days: 0` with a time already past = tomorrow at that time. A Saturday moves to Sunday. `assign_to`: the lead's counselor (default) or whoever logged the call. |
| `email` | `template` (a saved email id, from `GET /api/email-templates/`) | Emails the lead that saved email, filled for the lead. |
| `sms` | `text` | Sends an SMS at once, with `{{variables}}`. |
| `whatsapp` | `text` | Sends a WhatsApp message at once. |
| `status` | `status` (a status id) | Changes the lead's status. **Only this step changes a status**; without it the automation never touches the status (requirement 2). |

**When it runs:**
- a call is logged with that action or outcome (`POST /api/leads/{id}/calls/`): from Log a call, the side panel, the "Call not received" chip, everything;
- a call is **edited** to a new action or outcome (only the lead's newest call);
- a follow-up is **completed** with an action or a status (`POST …/followups/{id}/complete/`).

Each call (or follow-up) runs each automation **once**, even when edited again. Every active automation that matches runs, in their order.

**What the frontend does not do:** run anything. The backend runs automations when the call is saved, so Log a call needs no change to make them work.

**Skipped and failed steps:** a step that can't be done is skipped and the others still run. Examples: no number, SMS not set up, the saved email deleted, the status already set. Likewise, a step that breaks is marked failed. The call is saved either way. A **follow-up step is skipped when the call already sets its own next follow-up** (or the completed follow-up has a next one), so the lead never gets two.

The automation acts for the workspace: the person logging the call needs no right to email or message. They are recorded as who did it.

### A.2 API

```
GET /api/automations/                    // all, in order; no pages. ?trigger= ?action= ?status= ?is_active=
200 [ {
  "id": 3, "name": "Switched off", "is_active": true,
  "trigger": "status", "trigger_display": "Call outcome (status)",
  "action": null, "action_name": null,
  "status": 12, "status_name": "Switched off",
  "steps": [
    { "type": "whatsapp", "text": "Hi {{first_name}}, we tried to call you. When can we talk?" },
    { "type": "followup", "days": 1, "time": null, "purpose": "Call again", "assign_to": "counselor" }
  ],
  "position": 0,
  "created_by_name": "Admin", "updated_by_name": "Admin", "created_at": "…", "updated_at": "…"
} ]

POST   /api/automations/        { "name", "trigger", "action" | "status", "steps", "is_active"? }   → 201
PATCH  /api/automations/3/      any of them                                                        → 200
DELETE /api/automations/3/                                                                         → 204 (its past runs stay in the history)
POST   /api/automations/reorder/ { "ids": [5, 3, 4] }                                              → 200 the list in the new order
GET    /api/automations/options/                                                                   → what the editor needs (below)
```

```
GET /api/automations/options/
200 {
  "triggers": [ { "value": "action", "label": "Action picked" }, { "value": "status", "label": "Call outcome (status)" } ],
  "step_types": [ { "value": "followup", "label": "Follow-up" }, { "value": "email", "label": "Email" },
                  { "value": "sms", "label": "SMS" }, { "value": "whatsapp", "label": "WhatsApp" },
                  { "value": "status", "label": "Status" } ],
  "max_steps": 10,
  "followup": { "max_days": 90, "max_hours": 72,
                "assign_to": [ { "value": "counselor", "label": "Lead's counselor" }, { "value": "caller", "label": "Who logged the call" } ] },
  "channels": { "sms": { "ready": true, "max_length": 1000 }, "whatsapp": { "ready": true, "max_length": 4000 } },
  "variables": [ { "key": "first_name", "label": "First name", "group": "Lead", "sample": "Sita" }, … ]
}
```

- **Rights:**
  - reading the list and options is open to everyone signed in (Log a call uses it, see A.4);
  - adding, changing, deleting and reordering need "Can add / change / delete automation" (Settings › Roles); staff can always.
- **Checks (400):**
  - `{"name": ["Give it a name."]}`;
  - `{"action": ["Pick the action."]}` / `{"status": ["Pick the outcome."]}`;
  - `{"steps": ["Add at least one step."]}` or `{"steps": ["At most 10 steps."]}`;
  - per step, keyed by its position: `{"steps": {"0": ["A follow-up step needs days or hours (one of them)."], "1": ["Write variables with two braces each side: {{first_name}}."], "2": ["Pick a saved email."]}}`. Show each message under its step row.
  - Other step messages: "Days must be from 0 to 90.", "Time must be HH:MM, e.g. 10:00.", "Pick a status.", "Unknown step type: …".
- With `trigger: "action"` the server clears `status`, and the other way round, so switching the trigger in the form is safe.

### A.3 Settings › Automations (new tab next to Actions)

- **List:** name, "When: Switched off (outcome)" / "When: Seems interested (action)", the steps as small chips ("WhatsApp", "Follow-up in 1 day"), an on/off switch (`PATCH {is_active}`), drag to reorder (`reorder`), edit, delete.
- **Editor:**
  - name;
  - "When" = a trigger switch (Action | Call outcome), then a picker of actions (`GET /api/lead-actions/`) or statuses (`GET /api/lead-statuses/`);
  - "Then", a list of step rows with "Add step" (type picker), remove, and move up/down. Row fields by type:
    - Follow-up: "in [1] [days ▾]" (days | hours); "at [time]" only for days, optional ("Any time" when empty); purpose; "for [Lead's counselor ▾]";
    - Email: a saved-email picker;
    - SMS / WhatsApp: textarea with the variable picker and the saved-texts picker (`GET /api/message-templates/?channel=…`), counter and SMS parts. Hide SMS / WhatsApp in the type picker when the channel isn't `ready` (`options.channels`), or show it disabled with "SMS isn't set up on the server";
    - Status: a status picker, with the note "Changes the lead's status".
- **Delete:** "Delete this automation? Its past runs stay in the leads' history."

### A.4 Log a call and the side panel

- Nothing is required: automations run on the server.
- **Optional hint:** with the list from `GET /api/automations/?is_active=true`, show a small ⚡ on action chips and status options that have an automation, with a tooltip of its steps ("Sends WhatsApp, adds a follow-up tomorrow").
- **The hard-coded "Call not received" chip** (`use-call-not-received.ts`) can stay as it is. It posts a call with the "Call not received" status and creates its own follow-up. **Don't create a "Call not received" automation with a follow-up step while that chip still adds one**, or the lead gets two. When the chip is reworked to only post the call (with `status`), the follow-up can move into an automation.
- **After saving a call:** refetch the lead's follow-ups, timeline and status as you already do; an automation may have added a follow-up or changed the status.

### A.5 History

- **Lead timeline** (`GET /api/leads/{id}/timeline/`): new kind **`automation`**.
  - Title: "Automation: Switched off".
  - `detail`: "Outcome: Switched off · WhatsApp: To +9779800000001 · Follow-up: 8 Dec 2026". Skipped and failed steps say so: "SMS skipped: No Nepal mobile number."
  - `automation_run` is the run id (`null` on every other kind). Add an "Automations" chip to the kind filter and a ⚡ icon.
  - The message, email and follow-up it made also appear as their own items. Messages say "Automation" in their detail and have `source: "automation"`.
- **List of runs:** `GET /api/automation-runs/?lead=…` (also `?automation=`, `?call=`, `?followup=`), paged, newest first. Needs `lead.view_lead`.

```
{ "id": 9, "automation": 3, "automation_name": "Switched off", "reason": "Outcome: Switched off",
  "lead": 812, "lead_name": "Sita Sharma", "call": 4410, "followup": null,
  "steps": [ { "type": "whatsapp", "result": "done", "detail": "To +9779800000001", "message": 77 },
             { "type": "followup", "result": "done", "detail": "8 Dec 2026", "followup": 1200 } ],
  "summary": "WhatsApp: To +9779800000001 · Follow-up: 8 Dec 2026",
  "created_by": 3, "created_by_name": "Ram Thapa", "created_at": "…" }
```

Step `result` is `done`, `skipped` or `failed`. A done step carries the id it made: `message`, `email` or `followup`.

---

## B. Payment reminders by SMS / WhatsApp

The daily payment reminder (09:00, "Email templates › Automatic › Payment reminder") so far sent emails: before a due date, on the day and when late, then a call follow-up. Now:

- each email step (before / due today / late) can **also** go by **SMS** and **WhatsApp**;
- the **email can be turned off**, for SMS / WhatsApp only;
- the call step stays a follow-up for the counselor.

### B.1 The settings (same endpoints as today)

`GET /api/emails/automatic/`: the `payment_reminder` row's `reminder` object has new keys:

```
"reminder": {
  "days_before": 3, "late_days": 7, "call_days": 15,          // as before
  "email_on": true, "sms_on": false, "whatsapp_on": false,
  "message_steps": ["before_due", "due_today", "late"],        // which steps also go by SMS / WhatsApp
  "sms_text": "Dear {{first_name}}, {{reminder}}: {{amount_due}} for {{course}}, due {{due_on}}. Already paid? Please ignore this. - Skill Shikshya",
  "whatsapp_text": "Dear {{first_name}},\n\n{{reminder}}: *{{amount_due}}* for {{course}}, due {{due_on}}.\n\nSee your fees and pay here: {{fee_link}}\n\n…",
  "built_in_sms_text": "…", "built_in_whatsapp_text": "…",
  "sms_ready": true, "whatsapp_ready": true,                   // false: the server can't send on it yet
  "message_variables": [ { "key": "first_name", "label": "First name", "sample": "Sita" },
                         { "key": "amount_due", "label": "Amount due", "sample": "NPR 10,000" },
                         { "key": "fee_link", "label": "Fee page link", "sample": "https://…/fees/sample" }, … ]
}
```

`PUT /api/emails/automatic/payment_reminder/` takes them next to the existing fields (all optional):

```
{ "enabled": true, "email_on": true, "sms_on": true, "whatsapp_on": false,
  "message_steps": ["due_today", "late"],
  "sms_text": "Hi {{first_name}}, {{amount_due}} is due {{due_on}} for {{course}}. - Skill Shikshya" }
```

- `enabled` stays the **master switch** (nothing goes out while it is off).
- `message_steps`: one to three of `before_due`, `due_today`, `late`.
- **Texts:**
  - `sms_text` / `whatsapp_text` are the texts as written. Sending the built-in text, or a blank one, keeps the built-in, so later improvements reach this workspace too;
  - **Reset** (`POST …/payment_reminder/reset/`) also puts both texts back to the built-in ones.
- **Variables:** only those in `message_variables`: `first_name`, `name`, `course`, `batch`, `balance`, `reminder` ("Payment due today" / "Payment overdue" / "Payment reminder"), `amount_due`, `due_on`, `fee_link` (the student's fee page). The counselor and "my" variables don't exist here.
- **Checks (400):**
  - `{"sms_text": ["Unknown variable: {{my_name}}."]}`, one brace, or too long (SMS 1000 / WhatsApp 4000);
  - `{"email_on": ["Keep at least one of email, SMS or WhatsApp on."]}`.
- Admins only, like the rest of the page.

### B.2 On the Payment reminder page

Under the days, add a **"Send by"** block:

- [x] Email   [ ] SMS   [ ] WhatsApp. When `sms_ready` / `whatsapp_ready` is false, show that box disabled with "SMS isn't set up on the server".
- "SMS / WhatsApp for: [x] Before the due date [x] On the due date [x] When late". The call step is never a message.
- One textarea each for SMS and WhatsApp (shown when that channel is on):
  - the variable picker from `message_variables`, the counter, and "≈ 2 SMS" under the SMS box (`sms_parts` rule in `frontend-sms-whatsapp.md` §2);
  - "Reset to the built-in text" fills `built_in_*_text`.
- A preview with the samples (fill `{{key}}` with each variable's `sample` in the browser).
- Say what it costs: "One SMS per student per step. Sent one by one in the morning, 20–60 seconds apart."

### B.3 How it goes out (for the help text)

- **The same morning run** as the email. Each student gets **one** message per channel covering everything due (like the email), with the summed `amount_due` and the earliest `due_on`.
- **The number:** the student's phone, else their second phone, else the lead's number. With no usable number, that reminder is "Skipped: No mobile number."
- **Paced:** all of one morning's SMS go as **one bulk send**, one message at a time with a 20–60 s pause (same for WhatsApp). They show in the bulk sends list (`GET /api/message-batches/`) with no sender (`created_by` null), and an admin can **Stop** them there.
- **Each channel is its own step:** an SMS that fails is tried again the next morning without sending the email again, and the other way round. A stopped (cancelled) reminder message is skipped, not retried.
- **Turning SMS on later** sends it for the step each student is at now (e.g. "late"), even if the email for that step went days ago.

### B.4 Where it shows

- **Enrollment reminders list** (`GET /api/leads/{id}/enrollments/{enrollment_id}/reminders/`, as today): rows now also have `channel` `"sms"` / `"whatsapp"`, and `message` (the message id, `null` for email and follow-up rows). A message reminder's `status` follows its message: `sending` (queued), `sent`, `failed` (tried again tomorrow), `skipped` (no number, or stopped).
- **Lead timeline:** the `reminder` item ("Reminder: due today", detail "SMS · Sent") and the `message` item ("SMS sent", detail "… · Payment reminder").
- **Messages:** `source: "reminder"`, `created_by: null`.

---

## Checklist

- [ ] Settings › Automations tab: list (switch, reorder, delete) and the editor with typed step rows, using `/automations/options/`.
- [ ] Per-step error messages from `steps.{index}`.
- [ ] Optional ⚡ hint on action chips / outcomes in Log a call.
- [ ] Timeline kind `automation` (icon, filter chip, `automation_run`).
- [ ] Payment reminder page: Send by (Email / SMS / WhatsApp), message steps, SMS and WhatsApp texts with variables, counter, reset and preview.
- [ ] Reminders list and timeline: show the `sms` / `whatsapp` channel.
- [ ] Rights on Settings › Roles: automation, message template, send SMS, send WhatsApp.

## Backend notes

- Code: `apps/lead/automations.py` (engine), `apps/lead/automation_views.py` (API), `apps/lead/reminders.py` (reminder channels), `apps/lead/message_reports.py` (delivery reports).
- Migration `lead` 0084.
- Nothing is turned on by default: no automations exist, and the reminder SMS / WhatsApp are off until switched on.
- Not done on purpose: a "Call not received" automation made automatically (see A.4).
