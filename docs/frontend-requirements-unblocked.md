# Frontend guide: Feature Requirements, the items with no blockers

This guide covers the backend work for the items in "Skill Shikshya Lead Management System – Feature Requirements 1 and 2" that depend on nothing else. The numbers are the requirement numbers. The full plan for all 30 items is in `feature-requirements/implementation_plan_artifacts/implementation_plan.md`. Items 4, 6, 8, 9 and 15 are in `frontend-safe-items.md`.

| # | What | Backend | Frontend work |
|---|------|---------|---------------|
| 2 | "Call not received" keeps the lead's status | New endpoint | Use the new endpoint |
| 3 | Multi-select filters and "(Blank)" | Filters take lists | New multi-select filter control |
| 7 | Declutter the batch page | None | Layout only |
| 10 | Batch profit like the Batches page | Per-course totals and margin | Course cards, then batch cards |
| 14 | Save only / Save and send when marking complete | `send` flag | Two buttons in the dialogs |
| 16 | No "Starts on" in student emails | Done | None |
| 21 | Interested in next batch: batch, start date, auto follow-up | New model and fields | Batch and date fields, tab columns, batch "Interested" list |
| 23 | Cancel a follow-up with a reason | New endpoint and fields | Cancel button, reason dialog, cancelled display |
| 24 | No 977 in front of WhatsApp numbers | Intake fix, cleanup command | Optional `telHref` hardening |
| 25 | Responsive tables, "…" menu | None | Layout only |
| 27 | "Switch course" in Next action | `switch_course` on the call | Chip and course picker |
| 28 + 5 | Physical counselling remarks and sidebar section | New model and endpoints | Remarks dialog, "What's next?" step, new page |
| 29 | New student's open follow-ups are cancelled | Done | Refresh follow-up queries after converting |
| 30 | Record payment shows the picked lead | None | Picker fix |

All new fields are additive: older screens keep working until they are updated. Paths below start with `/api/`. Every lead endpoint needs the usual `X-Workspace` header.

---

## 2. "Call not received" never changes the status

**Problem today:** `src/pages/leads/components/use-call-not-received.ts` sends `status: <Call not received status id>` with the call, so a lead that was "Switched off" becomes "Call not received".

**Backend:** a new endpoint does the whole button.

```
POST /api/leads/{lead_id}/calls/not-received/
Body (all optional): { "call_timestamp": "2027-01-04T05:00:00Z", "phone_number": "9800000001" }
201: the call, like POST /api/leads/{id}/calls/
```

- It logs an outbound call with outcome and notes "Call not received", 0 seconds, the signed-in user as caller, and the lead's phone unless `phone_number` is given.
- It sets a follow-up for **tomorrow, any time** (Sunday when tomorrow is Saturday), for the same person as a normal call's next follow-up.
- **It never touches the lead's status.**
- Rights: `lead.add_leadcall`, and the user must be the lead's counselor (the same `counselor_needed` 400 as Log call).

**Frontend to do**
- In `use-call-not-received.ts`, replace the `useAddCall` body with a POST to `calls/not-received/`. Pass `call_timestamp` when the user picked a time, and `phone_number` when it isn't the main phone.
- Drop the `useLeadStatuses` lookup for the "call not received" status; it is not needed any more.
- Keep the same toast ("Recorded, follow-up for tomorrow/Sunday") and invalidate the same queries as now (calls, followups, lead).
- **Custom statuses such as "Hot lead"** need no work: Settings › Statuses already adds them (`/api/lead-statuses/`).

---

## 3. Filters: several values and "(Blank)"

**Backend:** these `/api/leads/` filters now take one value **or a comma list**. The word `blank` matches leads with nothing in that field. Values in one filter are ORed (any of them); different filters are ANDed.

| Param | Example | Blank means |
|---|---|---|
| `primary_course` | `?primary_course=12,34,blank` | No course |
| `assigned_counselor` | `?assigned_counselor=5,blank` | Unassigned |
| `status` | `?status=3,7` | No status |
| `priority` | `?priority=1,2` | No priority |
| `source`, `campaign`, `province`, `city`, `sector` | `?source=4,9` | Empty |
| `tags` | `?tags=2,6` | No tags |
| `origin` | `?origin=walk_in,social` | (no blank) |
| `join_type` | `?join_type=jrp,otj` | (no blank) |
| `enrollment_status` | `?enrollment_status=pending,confirmed` | (no blank) |

- A single value works exactly as before, so nothing breaks while the screen is being changed. The old `__in` and `__isnull` params still work.
- A wrong value (`?primary_course=python`, `?join_type=vip`) returns **400** with the field name as the key.
- `GET /api/leads/stage-counts/` and the tab counts use the same filters, so the counts follow.

**Frontend to do**
- New `MultiFilterSelect`, built on `src/components/ui/multi-combobox.tsx`: a popover with search, checkboxes, "Select all", **"(Blank)" at the top** (send `blank`), and Clear.
- `LeadFilterState` (`lead-filters.tsx`): change these fields to `string[]`. Join them with commas in `buildApiParams` (`src/hooks/use-leads.ts`) and in the URL query.
- Filter chip text: "Course: Python" for one, "Course: 3 selected" for more, "Course: (Blank)".
- Course options load only the first 100 today (`src/pages/leads/index.tsx:138`). Switch to a searchable list (`/api/courses/?search=`).
- The course filter matches the lead's **main course** only (the "Course" column), not every enquiry.

---

## 7. Declutter the batch page (frontend only)

`src/pages/batches/batch-detail.tsx`:
- Put the title, status badge, key dates and the actions menu on **one line**.
- Move the 9-field facts grid (around l.227-247) and the shifts list (l.248-250) into a collapsible **"Batch details"** panel, **collapsed by default**. Remember the open/closed state in localStorage.
- In `BatchSheet`, merge the 3 tiles and the paid-status bar into one compact summary strip.
- **Check:** on a 768px-tall window the student table starts in the first screen.

---

## 10. Batch profit: course cards like the Batches page

**Backend:** `GET /api/reports/batch-profit/` (same filters: `status`, `course`, `start_date`, `end_date`) now also returns:

```json
{
  "summary": { "batches": 2, "students": 2, "fees": "...", "collected": "35000.00", "owed": "...", "costs": "10000.00", "profit": "25000.00" },
  "courses": [
    {
      "course": 4, "course_name": "Python", "batches": 2,
      "by_status": { "upcoming": 0, "running": 1, "closed": 1 },
      "students": 2, "fees": "...", "collected": "35000.00", "owed": "...", "costs": "10000.00", "profit": "25000.00",
      "margin": "71.4"
    }
  ],
  "results": [ { "batch": 9, "course": 4, "course_name": "Python", "...": "...", "margin": "66.7" } ]
}
```

- `courses` holds the batches added up per course, in name order.
- `results` rows gain `course` (id) and `margin`.
- `margin` is profit as a percent of the money collected, with one decimal, as a string. It is `null` when nothing was collected.

**Frontend to do** (`src/pages/batch-profit/index.tsx`)
- **First level:** a grid of course cards styled like `CourseCard` on `src/pages/batches/index.tsx`. Each card shows the course name, number of batches (running/upcoming/closed from `by_status`), collected, costs, profit and a margin badge (green ≥ 0, red < 0). Add the same search box and status chips as on Batches.
- **Second level:** clicking a course shows its batch cards (filter `results` by `course`), with revenue, costs, profit, margin and status. Clicking a batch opens its money panel (`batch-money-panel.tsx`).
- Keep the date range filter.

---

## 14. Marking complete: "Save only" or "Save and send"

**Backend:** both completion endpoints take an optional `send`:

```
POST /api/course-batches/{id}/close/                      { "reason": "...", "close_anyway": false, "send": true }
POST /api/course-batches/{id}/shifts/{shift_id}/complete/ { "reason": "...", "send": false }
```

| `send` | Certificates |
|---|---|
| `true` | **Save and send**: given and emailed, even if the automatic Certificate email is off |
| `false` | **Save only**: given, not emailed |
| left out / `null` | As before: given, emailed if the automatic Certificate email is on |

Both replies gain `certificates: { "issued": 3, "sent": true, "send": true }`. `issued` counts the certificates given now (students who already had one are not counted again).

**Frontend to do**
- In `BatchCloseDialog` (`batch-close-dialog.tsx`) and the shift "Mark complete" dialog (`batch-detail.tsx`), replace the single confirm button with the two-button footer from `src/pages/certificates/issue-options.tsx`: **"Save and send"** (primary, sends `send: true`) and **"Save only"** (sends `send: false`).
- After success, show a toast: "Batch completed. 3 certificates sent." or "… 3 certificates saved." Link it to the batch's Certificates tab.
- Note for "Mark batch complete" in Master class (item 8): the button already shows in every workspace when the user has `course.change_coursebatch`. Please also add it to the course-batch **card** menu (`course-batches.tsx`), which today has only Edit and Delete.

---

## 16. No "Starts on" in student emails (no frontend change)

**Backend:** the **Starts on** row is gone from every student email table, as well as from the Teams emails:
- the enrollment received email;
- the invoice email;
- their previews.

"Class time" stays in the enrollment received and invoice emails. Previews come from the backend, so there is nothing to change on screen. The `{{starts_on}}` template variable still works for anyone who types it into the words.

---

## 21. Interested in next batch: which batch, when, and a call a week before

**Backend**

When the "Interested in next batch" action is chosen, send which batch it is. The backend saves the lead against that batch and creates a follow-up for the lead's counselor:
- **one week before the start, at 10:00 AM Nepal time** (Sunday instead of Saturday);
- or **today, any time**, if that day has already passed.

`next_batch` is accepted in three places:

```
POST /api/leads/{id}/calls/                                  { ..., "action": <next-batch action id>, "next_batch": {...} }
POST /api/leads/{id}/followups/{fid}/complete/               { "next": "next_batch", "next_batch": {...} }  (or an action of that kind)
```

The `next_batch` object is one of these:

```json
{ "course_batch": 31 }                                   // an existing batch (not closed): its own start date is used
{ "start_date": "2027-02-15", "course": 4 }              // batch not made yet: the date, and optionally the course (default: the lead's course)
```

- **Errors (400):**
  - `next_batch` without the next-batch action → `{"next_batch": ["Pick \"Interested in next batch\" to save a batch."]}`;
  - no date → `{"start_date": ["Give the date the batch starts."]}`;
  - a past date → `{"start_date": ["That batch has already started. Pick a coming one."]}`.
- `next_batch` is optional today, so the current screens keep working. **Please always send it from the new screens.**
- **One active interest per lead.** Picking another batch replaces it and cancels the old follow-up with the reason "Changed to another batch."
- **When the batch's start date changes**, the follow-up moves to a week before the new date by itself.
- **Closing:**
  - becoming a student marks the interest joined, and the follow-up is cancelled;
  - Not interested or Dead leads mark it dropped, and the follow-up is cancelled.
- History row on the lead timeline: **"Interested in Video Editing Feb"**, detail "Starts 15 Feb 2027" (and "Was: …" when it replaced another).

**Reading it**

`GET /api/leads/` rows and `GET /api/leads/{id}/` have a new field `next_batch` (null when there is none):

```json
"next_batch": {
  "id": 12, "course_batch": 31, "course_batch_name": "Video Editing Feb", "course": 4, "course_name": "Video Editing",
  "start_date": "2027-02-15", "followup": 881, "followup_at": "2027-02-08T04:15:00Z", "followup_status": "pending"
}
```

The lead list has new filters:
- `?interested_batch=<course batch id>`;
- `?interested_start_from=YYYY-MM-DD`;
- `?interested_start_to=YYYY-MM-DD`.

The batch's list of waiting leads (needs `lead.view_lead`), soonest call first:

```
GET /api/course-batches/{id}/interested/
{ "batch": 31, "count": 1, "results": [ { "id", "lead", "lead_name", "phone", "counselor", "counselor_name",
  "status_name", "start_date", "followup", "followup_at", "followup_status", "added_by_name", "added_at" } ] }
```

**Frontend to do**
- When the next-batch action is picked, show two fields inline in all three places:
  - Log a call's Action chips (`log-call-dialog.tsx`);
  - the side panel chips (`use-mark-action.ts` / `lead-side-panel.tsx`);
  - Complete follow-up (`complete-follow-up-dialog.tsx`).

  The two fields are:
  - **Batch:** a combobox of upcoming and running batches of the lead's course (`/api/course-batches/?course=<id>&status=upcoming`), with a last option "Batch not created yet".
  - **Start date:** filled from the batch and read-only when the batch has a date. Required and editable for "Batch not created yet".

  Send `next_batch` as shown above. Show the 400 messages under the fields.
- After saving, toast "Saved for Video Editing Feb. Follow-up on 8 Feb."
- On the **Next batch** tab of Leads, add **Batch** and **Starts** columns from `next_batch`, plus a batch filter (`interested_batch`).
- On the batch detail, add an **"Interested"** tab listing `/course-batches/{id}/interested/` (name, phone, counselor, follow-up date, status). Clicking a row opens the lead.

---

## 23. Cancel a follow-up with a reason

**Backend**

```
POST /api/leads/{lead_id}/followups/{id}/cancel/   { "reason": "Lead asked not to call" }
200: the follow-up
```

- **Allowed:** only pending or missed follow-ups, and only by the follow-up's person. Anyone else gets the usual 403 `followup_owner_needed` and takes it over first. Right needed: `lead.change_followup`.
- **Errors (400):**
  - no reason → `{"detail": "Say why the follow-up is cancelled."}`;
  - already closed → `{"detail": "This follow-up is already completed."}`.
- **Effect:** reminders and missed alerts stop.
- **History:** "Mina cancelled the follow-up", detail "Reason: … · <purpose>".
- **New read-only fields** on follow-ups (`/api/leads/{id}/followups/` and the global `/api/followups/`): `cancel_reason`, `cancelled_by`, `cancelled_by_name`, `cancelled_at`. They are cleared if the follow-up is reopened.
- `GET /api/followups/?status=cancelled` lists cancelled ones.
- The old `PATCH {status: "cancelled"}` still works and records who and when. It also takes an optional `cancel_reason`. **New screens should use `cancel/`**, which requires a reason.

**Frontend to do**
- Add **Cancel** to:
  - the Follow-ups list rows (`src/pages/follow-ups/index.tsx`), next to Complete or in the row's "…" menu (see item 25);
  - the lead's follow-ups tab;
  - the follow-up panel (`follow-up-panel.tsx`), which today sends a PATCH with no reason.
- Reason dialog: quick reasons ("Lead asked not to call", "Duplicate", "Already enrolled", "Wrong number", "Other") plus a text box. The reason is required.
- Cancelled rows: grey or struck through, with the line "Cancelled by Mina on 4 Jan 2027: Duplicate". Add a "Cancelled" option to the status filter.

---

## 24. No 977 in front of WhatsApp numbers

**Backend**
- New WhatsApp/Orbit chat leads are saved with the 10-digit local number. `9779851070456`, `+977 985-1070456` and `977 9851070456` are all saved as `9851070456`. Anything else is kept as given.
- Existing leads: a one-off command for the server (run by the backend team after deploy). It fixes WhatsApp leads' phone and second phone, their students' phones and their open follow-ups' numbers. Each lead gets a "Lead details edited: Phone" history row.

  ```
  python manage.py strip_977_from_whatsapp_leads --dry-run
  python manage.py strip_977_from_whatsapp_leads
  ```
- Duplicate matching already ignores 977, so nothing changes there.

**Frontend to do**
- The WhatsApp buttons keep working: `whatsappHref` (`src/lib/phone.ts`) adds 977 to a 10-digit number. Please check them once on lead-table, lead-side-panel, lead-detail, follow-up-panel, batch-sheet and student-detail-sheet after the cleanup.
- Optional hardening in `telHref`: when a number is 13 digits starting with `977`, prefix `+`, so any number not yet cleaned also dials correctly.

---

## 25. Responsive tables and the "…" menu (frontend only)

- **Lead table** (`src/pages/leads/components/lead-table.tsx`):
  - smaller fixed widths for Status, Counselor and Arrived;
  - the Lead cell flexes and truncates, with a tooltip;
  - the course goes on the Lead cell's second line instead of its own wide column.
- **Container-query breakpoints:** the page is already a container (`@container/main`).
  - **wide:** all actions inline;
  - **medium:** Call, WhatsApp and the main action (Convert to student / Record payment) inline, Log call in "…";
  - **narrow:** only Call inline, everything else in "…".
  - The "…" menu always lists **every** action, so nothing is ever cut off.
- **A shared `RowActions` component:** one config feeds both the inline list and the overflow menu. Use it on Follow-ups (Complete, Take over, Cancel from item 23), Students and Dues.
- **Check at:** 1024px with the side panel open, 1280px and 1440px.

---

## 27. "Switch course" in Next action

**Backend:** `POST /api/leads/{id}/calls/` takes `switch_course: <course id>`.

- The lead's main course becomes that course when the call is logged. Only the person logging the call is needed; they need **no** right to edit the lead.
- The old course's enquiry stays in the lead's enquiries, no longer primary, so you can still see what they first asked about.
- History: "Lead details edited: Course: Content Creation → AI Video Making", by the caller.
- The 201 reply has `primary_course` (the new id) when `switch_course` was sent.
- The same course, or none, changes nothing. An unknown id returns 400 `{"switch_course": [...]}`.

**Frontend to do**
- Add a **"Switch course"** chip to the Next action suggestions (`NEXT_ACTIONS` in `src/lib/quick-times.ts`, shown in `log-call-dialog.tsx`).
- Clicking it opens an inline course combobox, and the chosen course shows as "Switch to: AI Video Making ✕". It also fills Next action with "Switch course".
- Send `switch_course` with the call. After saving, refresh the lead header, the enquiries and the timeline.

---

## 28 + 5. Physical counselling

**Backend**

```
POST /api/leads/{id}/physical-counselling/                { "remarks": "Came with father…", "session_at": "2027-01-04T05:00:00Z" (optional, default now) }
GET  /api/leads/{id}/physical-counselling/                the lead's sessions, newest first (not paginated)
POST /api/leads/{id}/physical-counselling/{sid}/next/     { "status": 7, "action": 3, "followup_at": "2027-01-06T04:15:00Z", "purpose": "Share fee details" }
GET  /api/physical-counselling/                           the sidebar page (paginated)
```

**Saving remarks** (needs `lead.change_lead`, the same right as the Visited office switch):
- It turns **Visited office on**, with an edit history row, and saves the session.
- It writes a history row: **"Physical counselling"** with the remarks as detail.
- An empty remark returns 400 `{"detail": "Add the remarks of the counselling session."}`.
- A lead can have several sessions.

Session shape:

```json
{ "id": 5, "lead": 88, "remarks": "…", "session_at": "…", "counselled_by": 3, "counselled_by_name": "Mina",
  "status_after": 7, "status_after_name": "Seems to be interested", "action_after": 3, "action_after_name": "Responded",
  "followup": 900, "followup_at": "…", "created_at": "…" }
```

**`next/`** is the "What's next?" step:
- Send any of `status`, `action`, `followup_at` (+ `purpose`). At least one is needed, or it returns 400.
- It sets the lead's status and/or action the same way a call does. Not interested / next-batch actions need `lead.change_lead`.
- It creates the follow-up for the lead's counselor and keeps all of it on the session.

**`GET /api/physical-counselling/`** lists every lead with at least one session, newest session first (needs `lead.view_lead`). Row shape:

```json
{ "lead": 88, "lead_name": "Sita Rai", "phone": "98…", "primary_course": 4, "course_name": "Python",
  "assigned_counselor": 3, "counselor_name": "Mina", "status": 7, "status_name": "…", "status_color": "#…",
  "action": 3, "action_name": "…", "is_converted": false, "visited_office": true,
  "sessions_count": 2, "last_session": 9, "last_session_at": "…", "last_remarks": "…", "last_counselled_by_name": "Mina" }
```

- **Filters:**
  - `from_date`, `to_date`: a session on or between these days;
  - `counselled_by`;
  - `assigned_counselor`, `primary_course`, `status`, `action`.
- **Search:** `search` (name, phone, email).
- **Ordering:** `ordering=-last_session_at` (default) or `sessions_count`.
- **A lead stays in the list** after the next step, and after Visited office is turned off: the list is the log of sessions.

**Frontend to do**
1. When the Visited office switch is turned **on** (side panel `VisitedOfficeSwitch`, lead form, quick add), open a **"Physical counselling remarks"** dialog (remarks textarea, date/time defaulting to now). Saving calls `POST …/physical-counselling/`. That call turns Visited office on, so do **not** also PATCH `visited_office`. Cancelling leaves the switch off. Turning it off stays a plain PATCH.
2. After saving, the same dialog moves to step 2, **"What's next?"**: a status select (`OutcomeSelect`), action chips (`ActionChips`, e.g. Responded, Seems to be interested) and an optional follow-up time. "Save" calls `…/{sid}/next/`; "Skip" closes.
3. Sidebar: a **"Physical counselling"** item just **above "Online counseling"** (`src/components/layout/nav.ts`), plus a route in `src/App.tsx` and page `src/pages/physical-counselling/index.tsx`.
   - Table columns: Lead, Course, Counselor, Last remarks (2 lines, full text in a tooltip), Visited on, Status/Action, Sessions.
   - Filters and search as above. Clicking a row opens the lead.
4. Lead detail: list the sessions (`GET …/physical-counselling/`) in a "Physical counselling" panel. The timeline already shows them.

---

## 29. A new student's open follow-ups are cancelled

**Backend**
- When a lead becomes a student (confirm / enroll), its pending and missed follow-ups are **cancelled**, with the reason "The lead became a student." and the converting user.
- **Payment follow-ups** (the ones with `enrollment` set, for late dues) **stay**.
- The history shows each cancel.
- A one-off command cleans up students converted earlier (run by the backend team): `python manage.py cancel_student_followups --dry-run`, then without `--dry-run`.

**Frontend to do**
- Add `"followups"` to `CONFIRM_KEYS` (`src/hooks/use-leads.ts`) so the Follow-ups list and counts refresh after converting.

---

## 30. Record payment shows the picked lead (frontend only)

**Cause:**
1. Picking closes the popover, and `Combobox` clears its search (`src/components/ui/combobox.tsx`).
2. Then `useLeadOptions("")` loads the first 20 leads, which don't include the picked one.
3. No `selectedLabel` is passed, so the placeholder shows.

**Fix**
- Make `Combobox` keep the selected option object (or keep "Name · phone" in state and pass it as `selectedLabel`).
- Fix it in all five pickers with the same bug:
  - `enrollment-dialogs.tsx` (Record payment);
  - `enroll-dialog.tsx`;
  - `log-call-dialog.tsx`;
  - `follow-ups/schedule-follow-up-dialog.tsx`;
  - `otj/member-dialogs.tsx`.
- **Check:** pick a lead who is not in the first 20. The field shows "Name · phone".

---

## Checklist

- [ ] 2: "Call not received" posts to `calls/not-received/`; the status stays.
- [ ] 3: multi-select filters with "(Blank)" on Leads; comma lists in the URL.
- [ ] 7: batch details collapsed; the student list is at the top.
- [ ] 10: Batch profit as course cards, then batch cards, with margin.
- [ ] 14: "Save only" / "Save and send" in both Mark complete dialogs; Mark complete on course-batch cards.
- [ ] 21: batch and start date fields on the next-batch action (3 places); Next batch tab columns; batch "Interested" tab.
- [ ] 23: Cancel with reason on list rows, the lead's follow-ups and the panel; cancelled display and filter.
- [ ] 24: WhatsApp and call buttons checked after the cleanup; optional `telHref` `+977`.
- [ ] 25: `RowActions` with "…" overflow on Leads, Follow-ups, Students and Dues.
- [ ] 27: "Switch course" chip and course picker; `switch_course` sent.
- [ ] 28/5: remarks dialog on Visited office, "What's next?" step, Physical counselling page above Online counseling.
- [ ] 29: follow-ups refresh after converting.
- [ ] 30: all five lead pickers show the picked lead.

## Migrations

`lead` 0080 (follow-up cancel fields), 0081 (next batch interest, history kinds), 0082 (counselling sessions).

## One-off commands after deploy (backend team)

```
python manage.py strip_977_from_whatsapp_leads --dry-run && python manage.py strip_977_from_whatsapp_leads
python manage.py cancel_student_followups --dry-run && python manage.py cancel_student_followups
```
