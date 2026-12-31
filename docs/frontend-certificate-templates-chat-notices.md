# Frontend guide: certificate templates and Google Chat notices

Two additions to certificates:

| What | Who | Frontend work |
|---|---|---|
| **Certificate templates**: certificate designs made in the CRM (HTML with `{{tokens}}`) | Admins, or roles with the certificate template rights | A new Settings › Certificate templates page (list, form, preview) |
| **Google Chat notices**: when giving certificates, choose which events post to the certificate Chat space | Admins, or roles with "Can choose the Google Chat notices of certificates" | A template picker and a "Google Chat notices" checkbox group on the give, close-batch and complete-shift dialogs; a small edit on the certificate row |

All changes are additive. Existing screens keep working: leave out the new fields and certificates are given as before (the course's template or the built-in design, every Chat notice on). Paths start with `/api/`, and every call needs the usual `X-Workspace` header.

---

## 1. Rights

Read them from `GET /api/users/me/`: `is_staff` (admin) and `user_permissions` (strings such as `"course.add_certificatetemplate"`). **Admins (`is_staff`) have every right.**

| Right (`user_permissions`) | Shown on Settings › Roles as | Lets the user |
|---|---|---|
| `course.view_certificatetemplate` | Can view certificate template | Open the templates page (see the note below) |
| `course.add_certificatetemplate` | Can add certificate template | Make templates, use Preview |
| `course.change_certificatetemplate` | Can change certificate template | Edit, turn off or on, make default, use Preview |
| `course.delete_certificatetemplate` | Can delete certificate template | Delete an unused template |
| `course.choose_chat_notices` | Can choose the Google Chat notices of certificates | Tick or untick the Chat notices when giving certificates, and change them later |

`GET /api/permissions/` now lists these, so the role screen shows them without changes. No role has them yet; an admin gives them out.

- **Templates page in the menu:** show it to admins and to users with any of the four template rights.
- **Listing templates is open to everyone signed in**, because anyone who gives certificates needs the picker. The view right only decides whether the page appears in the menu.
- **Chat notices:** use `can_choose` from `GET /api/certificates/chat-notices/` (§3.1) rather than checking the right yourself.

---

## 2. Certificate templates page

Suggested place: **Settings › Certificate templates**, next to Settings › Certificate (signer, stamp, Chat webhook).

### 2.1 Endpoints

| Call | What |
|---|---|
| `GET /api/certificate-templates/` | The list, paginated like other lists (`count`, `results`). `?search=` finds a name. `?active=true` gives only the ones turned on. `?course=<course id>` gives the ones linked to a course. |
| `GET /api/certificate-templates/{id}/` | One template |
| `POST /api/certificate-templates/` | Make one |
| `PATCH /api/certificate-templates/{id}/` | Change one (send only what changed) |
| `DELETE /api/certificate-templates/{id}/` | Delete one that no certificate uses |
| `GET /api/certificate-templates/tokens/` | The `{{tokens}}` a template can use (§2.4) |
| `POST /api/certificate-templates/preview/` | Fill HTML with made-up values (§2.5) |

### 2.2 A template

```json
{
  "id": 3,
  "name": "Classic",
  "html": "<html>…{{full_name}}…</html>",
  "page_size": "a4_portrait",
  "courses": [4, 9],
  "course_names": ["Python", "Full Stack MERN"],
  "is_default": false,
  "is_active": true,
  "certificates_count": 12,
  "unknown_tokens": [],
  "created_by_name": "Admin",
  "updated_by_name": "Admin",
  "created_at": "2026-12-29T05:47:00Z",
  "updated_at": "2026-12-29T05:47:00Z"
}
```

| Field | Notes |
|---|---|
| `name` | Required, at most 120 characters, unique (case ignored) in the workspace. |
| `html` | Required: a full HTML page, up to 500,000 characters. It can be pasted from the website admin as is (same tokens). |
| `page_size` | The sheet the design is made for: `a4_portrait` (default) or `a4_landscape`. The PDF and printing use it with **no margins**, so a full-page design fills exactly one sheet. A template whose HTML has its own `@page` rule keeps it. |
| `courses` | Course ids. A certificate for one of these courses uses this template when the giver doesn't pick one. Use the existing course picker (multi-select). |
| `is_default` | The template for every course that has no linked template. Only one per workspace: making one default clears the others on the server, so refetch the list after saving. |
| `is_active` | Off: not offered in the picker and can't be given. Certificates already given with it keep it. The default must stay on (400 `{"is_active": "The default template must stay on."}`). |
| `certificates_count` | Read-only: how many certificates use it. |
| `unknown_tokens` | Read-only: `{{tokens}}` in the HTML that the CRM doesn't fill (for example a typo such as `{{ful_name}}`). They are printed as typed. Show a warning, not an error. |

**Which template a new certificate gets:** the one picked in the dialog, otherwise the newest active template linked to the course, otherwise the default template, otherwise the **built-in design** (today's certificate). So nothing changes until someone makes a template.

### 2.3 List and form

- **Columns:** Name; Courses (chips from `course_names`, or "All courses (default)" when `is_default`); Status (Active/Off badge, plus a "Default" badge); Used by (`certificates_count`); Updated (`updated_at` · `updated_by_name`); Actions (Edit, Preview, Delete).
- **Form fields:** Name; Page (a two-option toggle, "A4 portrait" / "A4 landscape"); Courses (multi-select); Default (switch); Active (switch); HTML (a large code editor, monospace, with line numbers if available).
- **Beside the editor:** a **Tokens** panel from §2.4. Clicking a token inserts it at the cursor. Show each token's `help` as a tooltip.
- **Below the editor:** a yellow warning while `unknown_tokens` is not empty: "These aren't filled by the CRM: {{ful_name}}". Take the list from the preview reply while typing, and from the saved template after saving.
- **Delete:** confirm first. If certificates use the template, the reply is `400 {"detail": "12 certificate(s) use this template, so it can't be deleted. Turn it off instead."}`. Show the detail and offer "Turn off" instead (`PATCH {"is_active": false}`). Hide Delete when `certificates_count > 0`.
- **Errors:** field errors come back as usual (`{"name": ["A certificate template with this name already exists."]}`). Show them under the field.

### 2.4 Tokens

`GET /api/certificate-templates/tokens/` returns:

```json
[{"token": "{{full_name}}", "name": "full_name", "help": "The student's name"}, …]
```

They are the website admin's tokens plus a few CRM ones:

| Token | Gives |
|---|---|
| `{{full_name}}`, `{{student_name}}` | The student's name |
| `{{email}}`, `{{phone}}`, `{{student_id}}` | The student's email, phone and ID |
| `{{certificate_number}}`, `{{certificate_id}}` | The number, e.g. FSM260001 |
| `{{course_name}}`, `{{course_batch_name}}` | The course |
| `{{batch_name}}`, `{{course_batch_id}}` | The batch and its id |
| `{{enrollment_date}}`, `{{start_date}}` | The day the batch started (`1 Jan 2026`) |
| `{{completion_date}}` | The completion date on the certificate |
| `{{issued_on}}` | The day it was given |
| `{{course_text}}` | The course's certificate text, with its bold parts |
| `{{verify_link}}` | The public check page for this certificate |
| `{{org_name}}`, `{{logo_url}}` | From Settings › Organisation |
| `{{signer_name}}`, `{{signer_title}}`, `{{signature_url}}`, `{{stamp_url}}` | From Settings › Certificate |
| `{{remarks}}` | Always empty in the CRM. It's kept so website admin templates don't print the raw token. |

Spaces inside the braces are fine (`{{ full_name }}`). The values are HTML-escaped on the server.

### 2.5 Preview

`POST /api/certificate-templates/preview/` with `{"html": "<the editor's HTML>", "page_size": "a4_portrait"}`. Send the form's current Page value; it defaults to portrait. It needs the add or change template right, so hide the button for others.

- **Reply:** `{"html": "<filled HTML>", "unknown_tokens": ["ful_name"]}`. The values are made up ("Aarati Sharma", "FSM260001", "Full Stack MERN"). The organisation, logo, signer, signature and stamp are the real ones from Settings.
- **Show it** in an `<iframe sandbox="" srcdoc={html}>`: sandboxed with no allowances, so scripts in a template never run in the CRM. Size the frame to the Page setting: **794 × 1123** px for A4 portrait, **1123 × 794** px for landscape. Then scale it with a CSS transform to fit the panel. A full-screen button is nice to have.
- **The page rule is already in it:** the returned HTML (like a certificate's HTML from the server) starts with an `@page` rule for the sheet, with no margins. So printing it from the browser, for example `iframe.contentWindow.print()`, gives one full sheet without cropping. Don't wrap it in a page box with its own size or margins.
- **PDF:** `POST /api/certificate-templates/preview/?as=pdf` with the same body returns the PDF (`application/pdf`). Open it in a new tab or download it. This is what students get attached to their email. It can look different from the HTML preview, because the PDF maker has its own CSS support, so offer both.
- **Live preview:** debounce it (about 800 ms after typing stops). Don't call it on every key.

**Images in templates:** the PDF only loads public `https://` (or `http://`) addresses and `data:` images. Local files and internal addresses are skipped, so the image just doesn't appear. Tell users to upload images (logo, background) to the usual uploads and paste the public link.

### 2.6 Where a template is used

- **Certificate PDF:** `GET /api/certificates/{id}/pdf/`, the email attachment and the public check's `?html=1` all use the certificate's template. A certificate given with no template keeps the built-in design.
- **Printing:** prefer opening the server PDF (`GET /api/certificates/{id}/pdf/`) over printing HTML in the browser. The PDF already has the right sheet size, so the print dialog picks it up. If you do print HTML, leave the browser's margins at "None" or "Default"; the page rule sets them to zero.
- **Changing a template's HTML** changes the PDF of every certificate that uses it. Say so under the editor: "Changes apply to the N certificates already given with this template" (N = `certificates_count`).

---

## 3. Giving certificates: template and Google Chat notices

### 3.1 Options for the form

`GET /api/certificates/chat-notices/` (needs the usual certificate read right, `lead.view_enrollment`):

```json
{
  "options": [
    {"value": "save", "label": "Save", "help": "Posts \"Certificate saved\" when it is saved without emailing the student."},
    {"value": "send", "label": "Send", "help": "Posts \"Certificate emailed\" or \"Certificate re-sent\" when it is emailed later from the list or the lead."},
    {"value": "save_and_send", "label": "Save and send", "help": "Posts \"Certificate issued and emailed\" when it is saved and emailed in one go."},
    {"value": "save_for_future", "label": "Save for future", "help": "Posts a red warning when it is given before the student's batch has finished (the batch is still running, or the completion date is after today)."}
  ],
  "default": ["save", "send", "save_and_send", "save_for_future"],
  "can_choose": true,
  "chat_space_set": true
}
```

- **`can_choose: false`:** hide the Chat notices group, and **don't send `chat_triggers`**. The server refuses it from such a user (§3.4) and turns every notice on.
- **`chat_space_set: false`:** no Chat webhook is saved on Settings › Certificate, so nothing posts. Show the group disabled, with "Set a Google Chat space on Settings › Certificate to use these" (link it for admins).
- **Caching:** fetch it when the dialog opens, or once per session.

### 3.2 What each notice means

| Notice (`value`) | Card posted to the Chat space | When |
|---|---|---|
| `save` | **Certificate saved** | Given with **Save only** (`send: false`), or given while the automatic certificate email is off |
| `save_and_send` | **Certificate issued and emailed** | Given with **Save and send** (`send: true`) |
| `send` | **Certificate emailed** (first time) or **Certificate re-sent** | Sent later with `POST /api/certificates/{id}/send/` |
| `save_for_future` | **⚠️ Given before the batch ends**, or **⚠️ Future completion date** | Given by hand while the student's batch hasn't finished (the batch isn't closed and its end date is after today, or it has no end date), or with a completion date after today. Closing a batch and completing a shift never count as "save for future" |

- **Always post, no checkbox:** **Certificate cancelled**, and **⚠️ Student left before the completion date**.
- **Email is separate:** unticking a notice never stops the email to the student. It only stops the Chat card.

### 3.3 The give dialog (`POST /api/certificates/give/`)

The existing dialog has students, completion date, early reason, and Save only / Save and send. It gains two optional fields:

```json
{
  "course_batch": 12,
  "enrollments": [101, 102],
  "completed_on": "2027-01-15",
  "early_reason": "Visa",
  "send": true,
  "template": 3,
  "chat_triggers": ["save_and_send", "save_for_future"]
}
```

| Field | Notes |
|---|---|
| `template` | Optional template id. **Left out or `null`:** the course's template, else the default, else the built-in design (§2.2). |
| `chat_triggers` | Optional. **Left out:** every notice on. **`[]`:** none. **Only for `can_choose` users.** The order doesn't matter, and repeats are ignored. |

**Template picker:** a select filled from `GET /api/certificate-templates/?active=true`.

- **First option:** "Automatic". Leave `template` out. Under it, write which one that will be: the first result of `?active=true&course=<the batch's course id>`, else the default one (`is_default`), else "Built-in design".
- **Then:** the active templates, the course's linked ones first.
- **A "Preview" link** opens the picked template's preview (§2.5, using its `html`).

**Google Chat notices** (only when `can_choose`) is a small group of four checkboxes with the labels and help from §3.1, all ticked by default.

- **Relevance:** the dialog only uses one of Save / Save and send, but **tick all four by default anyway**. `send` matters for a later Send, and the server ignores the ones that don't apply.
- **Hint:** when the batch is still running (the batch isn't closed, and its `end_date` is after today or empty), show a hint under "Save for future": "This batch hasn't finished, so this certificate counts as Save for future."
- **"Not finished" on the client:** the batch's `status !== 'closed'`, and `end_date` is empty or after today (Nepal time, as elsewhere). Or simply always show the hint text from `help`.

**Reply (as before):** `{"given": [<certificate>…], "had": 0}`, with the new certificate fields (§4).

### 3.4 Errors

| Reply | When | Show |
|---|---|---|
| `400 {"detail": "You can't choose the Google Chat notices of certificates."}` | `chat_triggers` sent by a user without the right | Shouldn't happen when you follow `can_choose`. Show the detail as a toast. |
| `400 {"detail": "That certificate template was not found."}` | Wrong or other-workspace id | Toast, then refetch the templates |
| `400 {"detail": "The certificate template \"Classic\" is turned off."}` | The template was turned off after the dialog loaded | Toast, then refetch the templates |
| `400 {"chat_triggers": {"1": ["\"cancel\" is not a valid choice."]}}` | Unknown value | Shouldn't happen with the options list |

Nothing is given when the call is refused.

### 3.5 Closing a batch and completing a shift

These also give certificates, so they take the same two optional fields:

- `POST /api/course-batches/{id}/close/`: `{"reason", "close_anyway", "send", "template", "chat_triggers"}`
- `POST /api/course-batches/{id}/shifts/{shift_id}/complete/`: `{"reason", "send", "template", "chat_triggers"}`

Add the template picker and (when `can_choose`) the Chat notices group to those dialogs, next to Save only / Save and send. The errors are the same as §3.4, and the batch isn't closed (or the shift completed) when they happen.

**"Save for future" here:** it posts only when the completion date is after today. Closing a batch or completing a shift means the students have finished, so there's no "Given before the batch ends" card.

---

## 4. Certificates list and row

Every certificate (`GET /api/certificates/`, `/give/` reply, `/send/` reply) now has:

| Field | What |
|---|---|
| `template` | Template id, or `null` (the built-in design) |
| `template_name` | Its name, or `null` |
| `chat_triggers` | The notices still on, e.g. `["save", "send", "save_and_send", "save_for_future"]`; `[]` is none |

Suggested UI:

- **Template column:** an optional "Template" column (`template_name`, or "Built-in").
- **Chat notices in the row menu:** for `can_choose` users, a "Google Chat notices…" item opens the same four checkboxes, ticked from `chat_triggers`, and saves with:

  `PATCH /api/certificates/{id}/chat-notices/` with `{"chat_triggers": ["send"]}`. It returns the certificate.

  Only `send` still matters after a certificate is given, since it decides whether a later **Send** posts. So label the dialog "Notices for later sends".
- **Without the right:** that PATCH answers `403`.

---

## 5. Checklist

- [ ] Settings › Certificate templates page: list, form with token panel, warning for `unknown_tokens`, HTML preview in a sandboxed iframe, PDF preview, delete or turn off. Shown to admins and users with any template right.
- [ ] Give dialog: template picker ("Automatic" + active templates) and Chat notices checkboxes (only when `can_choose`; disabled when `chat_space_set` is false). Send `template` and `chat_triggers` only when set.
- [ ] Close-batch and complete-shift dialogs: the same two controls.
- [ ] Certificates list: optional Template column; "Google Chat notices…" row action for `can_choose` users.
- [ ] Never send `chat_triggers` when `can_choose` is false.
- [ ] Template form: a Page toggle (A4 portrait / A4 landscape), sent as `page_size`, and used for the preview frame size and the preview call.
- [ ] TypeScript types: add `template: number | null`, `template_name: string | null` and `chat_triggers: ChatTrigger[]` to the certificate type, where `type ChatTrigger = 'save' | 'send' | 'save_and_send' | 'save_for_future'`. Add a `CertificateTemplate` type from §2.2, with `page_size: 'a4_portrait' | 'a4_landscape'`.
