# Frontend guide: roles and rights (item 17) and moving students to another workspace (item 6)

Backend branch: `feat/requirements-unblocked`. This guide covers what the frontend needs to change. Nothing here changes what staff (administrators) can do: they still do everything.

---

## A. Every right can be given to a role (item 17)

### What changed

Before, some pages and buttons worked only for staff: no role could be given them. Now each one has its own right, which an admin can give to any role in **Settings › Roles**:

- Settings pages
- automatic emails and email design
- roles and workspaces
- call minutes
- the export log
- resending and cancelling invoices
- deleting a lead for good
- stopping someone else's SMS/WhatsApp send

The Roles screen now gets its list of rights from the server, already grouped and labelled, so it no longer needs its own hard-coded list.

Payment accounts and course categories were also missing from the Roles screen, so only staff could add or edit them. They are on it now.

### A1. The signed-in user's rights

No change: `GET /api/users/me/` (and the login reply) has `user_permissions`, a list of `"app.codename"` strings, plus `is_staff` and `is_superuser`. Staff can do everything, whatever the list says.

### A2. Capabilities in `src/context/role.tsx` that were `"staff"`

Point these at the new rights. Staff still pass every check.

| Capability | Was | Now |
|---|---|---|
| `leads.purge` | `"staff"` | `"lead.purge_lead"` |
| `minutes.top_up` | `"staff"` | `"callminutes.add_callminutestransaction"` |
| `settings.view` | `"staff"` | any of the Settings rights in A3 (see the list below the table) |
| `roles.view` (editing roles) | staff | `"auth.add_group"`, `"auth.change_group"` or `"auth.delete_group"` |

Suggested new capabilities, one for each page or button in A3: `settings.storage`, `settings.email`, `settings.organisation`, `settings.certificates`, `settings.lead_exports`, `settings.tidycal`, `settings.fonepay`, `settings.messaging`, `settings.orbitchat`, `emails.automatic`, `emails.design`, `exports.log`, `minutes.view_all`, `invoices.resend`, `invoices.cancel`, `workspaces.add`, `workspaces.change`, `workspaces.delete`, `messages.stop_any`, `students.transfer`.

`settings.view` (whether the Settings menu shows) should be true when the user has **any** of these:

- `global_config.change_organisationsettings`
- `global_config.change_emailsettings`
- `global_config.change_storagesettings`
- `global_config.change_certificatesettings`
- `global_config.change_leadexportsettings`
- `global_config.change_tidycalsettings`
- `global_config.change_fonepaysettings`
- `global_config.change_messagingsettings`
- `orbitchat.change_orbitchatsettings`
- `lead.view_leadexport`
- `auth.add_group`, `auth.change_group`, `auth.delete_group`
- `workspace.add_workspace`, `workspace.change_workspace`, `workspace.delete_workspace`
- `callminutes.view_callminutestransaction`
- any of the Settings pages that were already rights-based: statuses, sources, actions, automations, payment accounts, and so on.

Show each Settings tab only when its own right is there.

### A3. Former staff-only pages and buttons, and their right

On each Settings page, **one right covers both seeing and saving** the page, including its Test button.

| Page or button | Address | Right |
|---|---|---|
| Settings › Organisation | `GET/PUT /api/settings/organisation/` | `global_config.change_organisationsettings` |
| Settings › Email (SMTP) | `GET/PUT /api/settings/email/`, `POST …/test/` | `global_config.change_emailsettings` |
| Settings › Cloud storage | `GET/PUT /api/settings/storage/`, `POST …/test/` | `global_config.change_storagesettings` |
| Settings › Certificates | `GET/PUT /api/settings/certificate/` | `global_config.change_certificatesettings` |
| Settings › Lead exports (switch) | `GET/PUT /api/settings/lead-exports/` | `global_config.change_leadexportsettings` |
| Settings › Lead exports (log) | `GET /api/lead-exports/` | `lead.view_leadexport` |
| Settings › TidyCal | `GET/PUT/DELETE /api/settings/tidycal/`, `…/test/`, `…/live-updates/` | `global_config.change_tidycalsettings` |
| Settings › Fonepay | `GET/PUT/DELETE /api/settings/fonepay/` | `global_config.change_fonepaysettings` |
| Settings › SMS and WhatsApp | `GET/PUT /api/settings/messaging/`, `POST …/test/` | `global_config.change_messagingsettings` |
| Settings › Orbit chat | `/api/settings/orbitchat/` and `…/test/`, `…/switch/`, `…/check-now/` | `orbitchat.change_orbitchatsettings` |
| Email templates › Automatic (includes the Payment reminder page) | `/api/emails/automatic/…` (list, save, reset, test) | `global_config.change_autoemail` |
| Email templates › Design | `GET/PUT /api/emails/design/` | `global_config.change_emaildesign` |
| Email preview | `POST /api/emails/preview/` | either of the two above |
| Settings › Roles: add / edit / delete | `POST/PATCH/DELETE /api/groups/…` | `auth.add_group` / `auth.change_group` / `auth.delete_group` |
| Settings › Roles: the list of rights | `GET /api/permissions/`, `GET /api/permissions/grouped/` | `auth.add_group` or `auth.change_group` |
| Settings › Workspaces: add | `POST /api/workspaces/` | `workspace.add_workspace` |
| Settings › Workspaces: rename, reorder | `PATCH /api/workspaces/{id}/`, `POST /api/workspaces/reorder/` | `workspace.change_workspace` |
| Settings › Workspaces: delete | `DELETE /api/workspaces/{id}/` | `workspace.delete_workspace` |
| Call minutes: top up | `POST /api/users/{id}/call-minutes/add/` | `callminutes.add_callminutestransaction` |
| Call minutes: everyone's balances and history | `GET /api/call-balance/`, `GET /api/users/{id}/call-minutes/transactions/`, `GET /api/call-minutes/history/` | `callminutes.view_callminutestransaction` (without it, the history shows only their own) |
| Invoice: email again | `POST /api/invoices/{id}/resend/` | `invoices.resend_invoice` |
| Invoice: cancel | `POST /api/invoices/{id}/cancel/` | `invoices.cancel_invoice` |
| Recycle bin: delete for good | `POST /api/leads/{id}/purge/` | `lead.purge_lead` (only a lead of the open workspace) |
| Stop someone else's SMS/WhatsApp send | `POST /api/message-batches/{id}/cancel/` | `lead.change_messagebatch`. Everyone can stop their own; `can_cancel` on each send already says so. |
| Payment accounts: add / edit / delete | `/api/payment-accounts/` | `lead.add_paymentaccount` / `change_…` / `delete_…` (new on the Roles screen) |
| Course categories: add / edit / delete | `/api/course-categories/` | `course.add_coursecategory` / `change_…` / `delete_…` (new on the Roles screen) |

`GET /api/workspaces/` now returns the managed fields (`counts`, `users_count`, `blocked_reason`, `position`) to anyone with any of the three workspace rights, not only staff.

Without the right, these addresses answer **403**.

### A4. The Roles screen: rights from the server

Replace the role editor's hard-coded list with:

```
GET /api/permissions/grouped/
```

```json
{
  "sections": [
    {
      "section": "Leads",
      "groups": [
        {
          "key": "lead.lead",
          "title": "Lead",
          "rights": [
            { "id": 84,  "perm": "lead.view_lead",  "codename": "view_lead",  "label": "See",
              "description": "Open the Leads list and lead pages. Also the overview reports." },
            { "id": 81,  "perm": "lead.add_lead",   "codename": "add_lead",   "label": "Add", "description": "" },
            { "id": 459, "perm": "lead.purge_lead", "codename": "purge_lead", "label": "Delete for good",
              "description": "Empty a lead out of the recycle bin. It can’t be brought back." }
          ]
        }
      ]
    }
  ]
}
```

- **Sections, in order:**
  1. Leads
  2. Lead setup
  3. Email, SMS and WhatsApp
  4. Students and enrollments
  5. Courses and batches
  6. Money
  7. B2B
  8. OTJ
  9. Tasks and call minutes
  10. Users, roles and workspaces
  11. Settings
- **Each group** is one kind of record, for example "Calls", "Follow-ups" or "Settings › Fonepay". Its rights come in the order See, Add, Edit, Delete, then the special ones.
- **Show** `label` as the checkbox text, `description` (when not blank) as help text under it or on hover, and `title` as the group heading.
- **Save** with the `id`s, exactly as now: `PATCH /api/groups/{id}/ {"permissions": [ids…]}`.
- **Suggested UI:** a "select all" per group and per section, and a search box over `label`, `title` and `description`.

The paged `GET /api/permissions/` still works. Each row now also has `perm`, `section`, `label` and `description`, and `content_type_name` is the same heading as `title`.

### A5. Role editors who aren't staff

Someone who isn't staff but has a role right (`auth.add_group` / `change_group` / `delete_group`):

- **Gives or takes away only rights they hold themselves.** Otherwise `PATCH`/`POST` answers **400**:
  `{"permissions": ["You can only give or take away rights you have yourself: Lead: Add, Payment: Delete."]}`
- **Can't give rights the Roles screen doesn't offer.** Answer **400**: "Some of these rights can’t be given to a role."
- **Deletes only a role whose rights they all hold.** Otherwise **403**: "You can’t delete the Counselor role: it has rights you don’t have (…)."
- **Renaming** a role is always fine.

In the editor, **disable the checkboxes of rights the editor doesn't hold** (unless they're staff), with the hint "You don’t have this right yourself". Checked boxes they can't touch then stay as they are.

This works together with an existing rule on the Users screen: someone who isn't staff can't give a user a role that has rights they lack.

### A6. Notes

- **Seeing reports:** this still follows the existing rights. Overview needs `lead.view_lead`. Revenue, who owes, batch profit and enrollments need `lead.view_payment`. Agents need `lead.view_enrollment`. There's no separate reports right.
- **Still staff-only, on purpose (security):**
  - making or removing administrators;
  - changing a staff user;
  - approving email changes.
  Item 18 (Super Admin) decides these.
- **Voice notes and recordings:** the person who recorded one, or staff, can delete it. `lead.delete_voicenote` still means "delete your own".

---

## B. Moving a student to another workspace (item 6)

The client's rule: **only the student moves**. Their enrollments, payments, invoices, batch seats, Teams licences and certificates stay in the old workspace, still linked to the student.

### B1. What moves and what stays

| Moves to the new workspace | Stays in the old workspace (still linked) |
|---|---|
| The lead: calls, notes, enquiries, documents, voice notes, history, pending follow-ups (dues follow-ups included) | Enrollments, payments, payment plans, money entries |
| The student record and its documents | Invoices and receipts |
| Emails and SMS/WhatsApp sent to the lead | Batch seats, so the old batch sheet still lists the student |
| | Certificates |
| | Emails about an enrollment, invoice or certificate, and payment-reminder SMS/WhatsApp |

In the old workspace, the student still shows on batch sheets, Dues, Who owes and the revenue reports, as before. Payment reminders for those enrollments keep going out from the old workspace.

In the new workspace, the student is on the Students page. Their old enrollments aren't listed there, because they belong to the old workspace. New enrollments made in the new workspace stay there.

### B2. Who can move a student

Moving a student needs the new right **`student.transfer_student`** ("Move to another workspace", in Students and enrollments). Moving a lead that isn't a student still needs `lead.transfer_lead`. A user with only one of the two moves only that kind. The preview gives the reason for each one they can't move.

A lead counts as a student when it is converted, has a student record or has any enrollment.

### B3. API: the existing transfer, now also for students

```
POST /api/leads/transfer/
{
  "students": [12, 15],          // student ids (new); or "leads": [lead ids]; or both
  "workspace": "masterclass",
  "counselor": 7,                // optional, as before
  "note": "Moving to Master class",
  "dry_run": true
}
```

- `students` takes student ids from the Students page or the batch sheet. Each means its lead. A student with no lead gives **400**: "A student without a lead can’t move."
- Neither `leads` nor `students` gives **400**: "Pick the leads or students to move." There's a limit of 200 together.
- The right needed is `lead.transfer_lead` or `student.transfer_student` (see B2).

The `dry_run` rows now also have:

```json
{
  "id": 301, "name": "Gita Sharma", "reference_number": "L-00301",
  "reason": null,
  "is_student": true,
  "stays_behind": {
    "enrollments": 1, "payments": 3, "invoices": 2, "certificates": 0,
    "dues_followups_moving": 1
  },
  "counselor": {"id": 7, "name": "Mina"}, "counselor_stays": true,
  "same_phone": null
}
```

`stays_behind` is `null` for a lead that isn't a student. The new `reason` texts are:

- "This is a student. Moving students needs the "Move students to another workspace" right."
- "Moving leads needs the "Move leads to another workspace" right."

The real move (`dry_run: false`, note required) answers `{workspace, moved: [lead ids], skipped: [{id, name, reason}]}`, as before.

### B4. Where to put it

- **Students page** and **batch sheet:** "Move to another workspace" in the row menu, and on the bulk bar when rows are ticked. Show it only with `student.transfer_student`.
- **Lead page of a student:** the existing "Move to another workspace" menu item now works for students too.
- **Dialog:** reuse the lead transfer dialog (workspace → counselor → note, with the preview). For students, show under each name:
  "Stays in B2C: 1 enrollment, 3 payments, 2 invoices." If `dues_followups_moving` > 0, add: "1 dues follow-up goes along."

### B5. After a move

- **Old workspace:** a batch sheet or Dues row of a moved student links to a lead in another workspace. Opening it there answers 404. Show the row as before, and on 404 say "This student moved to another workspace."
- **Timeline:** the lead's timeline in the new workspace has the usual "Workspace" history row with the note.

---

## Checklist

- [ ] `role.tsx`: point the `"staff"` capabilities at the rights in A2, and add a capability for each page in A3.
- [ ] Settings menu and tabs: each tab shows with its own right. Settings shows when any of them is there.
- [ ] Roles screen: use `GET /api/permissions/grouped/`, with labels, descriptions, select-all per group and section, and search.
- [ ] Roles screen for editors who aren't staff: disable rights they don't hold, and show the 400/403 messages from A5.
- [ ] Payment accounts and course categories: add/edit/delete follow their rights instead of `is_staff`.
- [ ] Invoices: Email again and Cancel follow `invoices.resend_invoice` and `invoices.cancel_invoice`.
- [ ] Recycle bin: Delete for good follows `lead.purge_lead`.
- [ ] Call minutes: top up and everyone's balances follow their rights.
- [ ] SMS/WhatsApp sends: Stop follows `can_cancel` (no change).
- [ ] Students page, batch sheet and the student's lead page: Move to another workspace, with `students` in the body and the "Stays in …" preview.

## Backend notes

- The catalogue is in `apps/account/rights.py`. A test (`apps/account/test_rights.py`) fails when a view checks a right the Roles screen doesn't offer, or when anything is left staff-only.
- **New rights:** `lead.purge_lead`, `invoices.resend_invoice`, `invoices.cancel_invoice`, `student.transfer_student`.
  - Migrations: `lead 0085`, `invoices 0010`, `student 0009`.
  - Nobody gets them on deploy. These pages were staff-only, so no role loses anything.
- **Enrollments are now scoped by their course's workspace** (`apps/workspace/scoping.py`), and so are the payments, invoices and plans under them. This is what keeps them in the old workspace when a student moves. Up to now every enrollment's course was in its lead's workspace, so nothing changes for students who haven't moved.
