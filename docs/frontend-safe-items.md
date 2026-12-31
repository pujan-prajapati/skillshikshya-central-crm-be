# Frontend guide: requirements 4, 6, 8, 9 and 15 (the safe parts)

This guide covers the low-risk parts of these requirements from "Skill Shikshya Lead Management System – Feature Requirements". It follows `frontend-requirements-unblocked.md`. The full plan is in `feature-requirements/implementation_plan_artifacts/implementation_plan.md`.

| # | What | Backend | Frontend work |
|---|------|---------|---------------|
| 4 | Remarks in the Follow-ups list | New read-only fields | A remarks block in each row |
| 9 | Dues page | Dues owner, more row fields, bulk reminders | Default view, owner picker, checkboxes, edit due dates |
| 15 | Email from every student list | Bulk email takes students and enrollments | Checkboxes and a bulk bar on the student lists |
| 6 | Batch screen: repeat, change course/batch, email | Nothing new | Row menu items and the bulk bar |
| 8 | Mark batch complete in Master class | Nothing new | Add it to the batch card menu |

**SMS and WhatsApp** are now in `frontend-sms-whatsapp.md`: add them next to Email on the same bars. Automations (requirement 1) and SMS / WhatsApp payment reminders are in `frontend-automations.md`.

Everything is additive: existing screens keep working. Paths start with `/api/`, and every call needs the usual `X-Workspace` header.

---

## 4. Remarks in the Follow-ups list

**Backend:** every follow-up from `GET /api/followups/` (the Follow-ups page) and `GET /api/leads/{id}/followups/` now has these read-only fields:

| Field | What |
|---|---|
| `remarks` | The one text to show (see the order below), or `""` |
| `remarks_source` | Where it came from: `followup`, `call`, `last_call`, `lead`, or `null` |
| `remarks_by` | Who wrote it (not for `lead`) |
| `remarks_at` | When (ISO), not for `lead` |
| `call_notes` | The note of the call that set this follow-up, or null |
| `last_call_notes` | The lead's newest call note, or null |
| `lead_notes` | The lead's own notes, or null |

`remarks` is the first of these that has text:
1. **`followup`**: the note written when the follow-up was completed;
2. **`call`**: the note of the call that set this follow-up;
3. **`last_call`**: the lead's newest call note;
4. **`lead`**: the lead's notes.

The client hasn't said which one "remarks" means. Show `remarks`; the separate fields are there if they choose one later. The list stays at one query per page (no extra query per row).

**Frontend to do** (`src/pages/follow-ups/index.tsx`, `FollowUpItem`, and the adapter in `src/hooks/use-followups.ts`):
- Add the fields to the row type.
- In the empty middle of the row, show `remarks` clamped to **2 lines**, with the full text in a tooltip.
- Under it, in small grey text: who and when (`remarks_by · 4 Jan`), or "Lead notes" when `remarks_source` is `lead`.
- Hide the block on narrow widths (see item 25 in the earlier guide). Show nothing when `remarks` is empty.

---

## 9. Dues page

### 9.1 Who chases a batch's dues

**Backend**

```
POST /api/course-batches/{id}/dues-owner/      { "user": 12 }   or   { "user": null } to clear
200: { "batch": 31, "dues_owner": 12, "dues_owner_name": "Sita Owner" }
```

- **Right:** `course.change_coursebatch`.
- **400** for a user who is inactive or doesn't exist.
- The batch (`GET /api/course-batches/…`) shows `dues_owner` and `dues_owner_name`. They are read-only on the normal batch PATCH; use the endpoint above.
- **For now the owner only groups and filters the Dues page.** Payment reminder calls still go to each lead's counselor, until the client says the owner should get them.

### 9.2 Who owes: new fields and filter

`GET /api/reports/who-owes/`:

- **New filter:** `?dues_owner=<user id>`, or `?dues_owner=none` for batches with no owner. The other filters stay as they were (`course`, `batch`, `counselor`, `seat`, `late_only`).
- **`by_batch` rows** gain `dues_owner` and `dues_owner_name`.
- **Student rows (`results`)** gain:
  - `dues_owner`, `dues_owner_name`;
  - `email`;
  - `current_batch`, `current_batch_name`: where the student sits now. Money stays on the first batch (`batch`), so a student who moved shows under that batch.

  They already had `enrollment`, `lead`, `next_due_on` and `next_due_amount`.

### 9.3 Reminders to many students at once

```
POST /api/enrollments/send-reminders/     { "enrollments": [101, 102, 103] }      (at most 200)
200: {
  "sent": 1,
  "sent_to": [ { "enrollment": 101, "name": "Ram Shrestha", "to": "ram@example.com" } ],
  "skipped": [ { "enrollment": 102, "name": "…", "reason": "Nothing is left to pay" },
               { "enrollment": 103, "name": "…", "reason": "No email address" } ]
}
```

- This is the same email as Send reminder on the student sheet (`POST …/enrollments/{id}/send-reminder/`), once for each student.
- `reason` is one of "Nothing is left to pay", "No email address", "Not found", or the mail error.
- **Right:** `lead.change_enrollment`, the same as the single reminder.
- **400** for an empty or wrong list, or more than 200.

### 9.4 Frontend to do (`src/pages/dues/index.tsx`)

1. **Open in "By batch":** `useState<OwedView>("batch")` instead of `"students"`.
2. **By batch rows:**
   - show the owner (avatar and name) and a picker (user combobox) that calls `dues-owner/`; show it only to users with `course.change_coursebatch`;
   - expanding a row shows its students (`results` filtered by `batch`);
   - add an owner filter ("My batches" = `dues_owner=<me>`, plus "No owner").
3. **Students table:**
   - add **checkboxes** (one, page, all) and a sticky bar "3 selected · **Send reminder** · Email · Clear";
   - **Send reminder** calls `send-reminders/`;
   - **Email** opens the bulk composer with `enrollments` (see 15);
   - after sending, toast "Reminder sent to 2. 1 skipped: no email address" with a "See who" link listing `skipped`.
4. **Row "…" menu:** "Edit due dates" opens the existing `ChangeDueDatesDialog` (from `enrollments-panel.tsx`), which calls `POST /api/leads/{lead}/enrollments/{enrollment}/due-dates/`; refresh the report after saving. Also "Send reminder" (the single endpoint) and "Open student".
5. When `current_batch` differs from `batch`, show "Now in {current_batch_name}" under the batch name.

---

## 15. Email from every list of students

> **New:** addresses typed in besides the people picked (`extra_emails`), and each bulk email kept as one send with a history (`GET /api/email-batches/`). See `frontend-send-extras-and-history.md`.

**Backend:** `POST /api/leads/bulk-email/` now takes students and enrollments as well as leads. Each student or enrollment means its lead, and a person picked twice gets one email.

```
POST /api/leads/bulk-email/
{ "students": [5, 9], "enrollments": [101], "leads": [], "subject": "...", "body": "<p>Hi {{first_name}}</p>", "template": null, "dry_run": false }
```

- At least one of `leads` / `students` / `enrollments` is required, or it returns 400 `{"leads": ["Pick at least one person."]}`.
- At most **200 people** in all.
- **A student with no lead** can't be emailed from here:
  - with `dry_run: true`, the reply adds `"no_lead": [{"id": 9, "name": "…"}]`;
  - on send, they appear in `skipped` as `{"id": 9, "name": "…", "reason": "No lead", "student": true}`.
- The email goes to the lead's email address (like all bulk emails) and shows in the lead's History.
- **Right:** `lead.send_email`, as before.

**Frontend to do**
- Make the bulk mode of `email-composer.tsx` and the hooks `useBulkEmailCheck` / `useSendBulkEmail` (`src/hooks/use-email.ts`) take `{ leads?, students?, enrollments? }` instead of lead ids only.
- Show the `no_lead` count in the check step: "1 student has no lead and won't get it".
- Add row checkboxes, select-all and the sticky bar (only **Email** for now) to:

  | List | Send |
  |---|---|
  | Students (`src/pages/students/index.tsx`) | `students` |
  | Batch sheet, every section (`src/pages/batches/batch-sheet.tsx`) | `enrollments` (each row has `enrollment`) |
  | Dues (9.4) | `enrollments` |
  | Certificates (batch tab and `/certificates`) | `enrollments` |
  | OTJ members (already has checkboxes) | `leads` |

- The email goes **only to the rows ticked**: one ticked, one email; all ticked, all of them.
- Clear the ticks when the filter or page changes. "Select all" selects what the current filter shows, up to 200, with a clear message above that.
- Build the checkbox column and bar once and reuse it on every list.

---

## 6. Batch screen: repeat, change course or batch, email

**Backend:** nothing new; these already exist.
- Batch sheet rows (`GET /api/course-batches/{id}/sheet/`) carry `enrollment`, `lead` and `student`.
- Repeat: `POST /api/leads/{lead}/enrollments/{enrollment}/repeat/` (with `course-check`), described in `frontend-otj-jrp-repeat-course-change.md`.
- Change course with preview, and move to another batch: same doc.
- Email: section 15 above, with `enrollments`.

**Frontend to do** (`src/pages/batches/batch-sheet.tsx`)
- Row "…" menu: add **"Repeat this batch"** (reuse the repeat dialog from `enrollments-panel.tsx`) next to the existing "Change batch or course".
- Add the checkbox column, select-all per section and the bulk bar (Email) from section 15.
- **Not now:** "Transfer to another workspace". It needs a client decision about money, invoices and certificates.

---

## 8. Mark batch complete in Master class

**Backend:** nothing new. `POST /api/course-batches/{id}/close/` works in every workspace. It takes `send` for Save only / Save and send, described in `frontend-requirements-unblocked.md` §14.

**Frontend:**
- The button already shows on the batch page in every workspace, when the user has `course.change_coursebatch` and the batch isn't closed.
- Please add **"Mark batch complete"** to the course-batch **card** menu as well (`src/pages/batches/course-batches.tsx`), which today has only Edit and Delete. Open the same `BatchCloseDialog`.
- If it still seems missing for the client, check which user and batch: the right, or the batch already being closed, are the usual causes.

---

## Checklist

- [ ] 4: remarks block (2 lines, tooltip, who/when) in Follow-ups rows.
- [ ] 9: Dues opens on By batch; owner picker and owner filter; student checkboxes with Send reminder and Email; "Edit due dates" in the row menu; "Now in …" for moved students.
- [ ] 15: the composer takes students and enrollments; checkboxes and the Email bar on Students, Batch sheet, Dues, Certificates and OTJ members; `no_lead` shown.
- [ ] 6: "Repeat this batch" in the batch sheet row menu; bulk Email on the sheet.
- [ ] 8: "Mark batch complete" in the course-batch card menu.

## Migrations

`course` 0026 (batch dues owner).
