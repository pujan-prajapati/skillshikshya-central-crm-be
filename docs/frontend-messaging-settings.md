# Frontend guide: Settings › SMS and WhatsApp

Admins can now set the SMS and WhatsApp provider accounts from the CRM. Before this, the server's `.env` file was the only place to set them.

- **SMS** goes through **Easy Service**. Its settings are the endpoint, the API key (`x-api-key`), the **NT sender ID** and the **Ncell sender ID**.
- **WhatsApp** goes through **Branding Beam**. Its settings are the endpoint, the API key (`x-api-key`) and the "typing" delay.

**How a value is chosen.** Each value the admin leaves blank uses the server's `.env` value. This works **field by field**: for example, an admin can save only a new SMS key and keep the server's endpoint and sender IDs. A change applies to the next message sent, with no restart.

**One setting for the whole CRM.** These settings are the same in every workspace, like Cloud storage. The `X-Workspace` header is still sent as usual, but it doesn't change anything here.

**API keys never come back.** The server keeps them encrypted and never sends a key to the browser. It only says whether one is saved and whether one is in use. They are encrypted, not hashed, because the server has to read a key back to send messages.

Related guide: `frontend-sms-whatsapp.md` covers the sending screens. Its `GET /api/messages/channels/` → `ready` now follows these settings too.

## In short

| What | Call | Who |
|---|---|---|
| Load the page | `GET /api/settings/messaging/` | Admins (`is_staff`) only |
| Save | `PUT /api/settings/messaging/` | Admins only |
| Test button (sends one real message) | `POST /api/settings/messaging/test/` | Admins only |

Everyone else gets `403`. Put the page under Settings next to Email and Cloud storage, and only show it to admins.

---

## 1. Load: `GET /api/settings/messaging/`

```json
{
  "sms": {
    "ready": true,
    "source": "saved",
    "endpoint":        { "saved": "",            "in_use": "https://sms.example.com/api/v1/sms", "source": "server" },
    "api_key":         { "saved": true,          "set": true,                                  "source": "saved"  },
    "nt_sender_id":    { "saved": "SkillShikshya", "in_use": "SkillShikshya",                  "source": "saved"  },
    "ncell_sender_id": { "saved": "",            "in_use": "SKILL_NCELL",                       "source": "server" }
  },
  "whatsapp": {
    "ready": false,
    "source": "none",
    "endpoint": { "saved": "",   "in_use": "",   "source": "none"   },
    "api_key":  { "saved": false, "set": false,  "source": "none"   },
    "delay_ms": { "saved": null, "in_use": 1500, "source": "server" }
  },
  "updated_at": "2026-12-29T10:15:00+05:45",
  "updated_by_name": "Admin Name"
}
```

### Each field

| Key | Meaning |
|---|---|
| `saved` | What the admin saved on this page. `""` (or `null` for `delay_ms`) means nothing is saved, so the server's value is used. Bind the form input to this. |
| `in_use` | The value messages actually use right now: the saved one, else the server's. Show it as the input's placeholder or hint when `saved` is blank. |
| `source` | Where `in_use` came from: `"saved"` (this page), `"server"` (the server's `.env`) or `"none"` (set nowhere). |

**`api_key` has a different shape.** The key itself is never sent:

| Key | Meaning |
|---|---|
| `saved` | `true` when a key is saved on this page. |
| `set` | `true` when a key is in use, whether it was saved here or comes from the server. |
| `source` | `"saved"`, `"server"` or `"none"`. |

### Each channel

| Key | Meaning |
|---|---|
| `ready` | `true` when the channel has both an endpoint and a key, so messages can be sent on it. When `false`, the SMS or WhatsApp buttons are hidden everywhere in the CRM. |
| `source` | `"saved"` when at least one value of the channel is saved on this page. Otherwise `"server"` when `.env` has at least one, else `"none"`. |

`updated_at` and `updated_by_name` describe the last save. Both are `null` / `""` before the first save.

### Suggested UI

Use two cards, **SMS (Easy Service)** and **WhatsApp (Branding Beam)**. Each card has:

- **A status badge** from `ready`: "Ready" (green) or "Not set up" (grey).
- **Endpoint:** a URL input bound to `endpoint.saved`.
  - When `saved` is blank and `in_use` isn't, use the placeholder `in_use` and the hint "Using the server's value".
  - When `source` is `"none"`, use the hint "Not set".
- **API key:** a password input that is **always empty** when the page loads. Its placeholder depends on the key's state:
  - `saved: true`: "•••••••• saved. Leave blank to keep it."
  - `saved: false, set: true`: "Using the server's key. Type one to replace it here."
  - `set: false`: "Not set".
  - When `saved` is true, add a **Remove saved key** button. It sends `api_key_clear: true` (§2); after that, the server's key is used, if it has one.
- **SMS only:** "NT sender ID" and "Ncell sender ID" text inputs, shown the same way as the endpoint. These are the sender names approved with Nepal Telecom and Ncell.
- **WhatsApp only:** "Typing delay (ms)", a number input bound to `delay_ms.saved`.
  - Empty means the server's value (`in_use`, 1500 by default).
  - Allowed: 0 to 60000.
  - Hint: "How long WhatsApp shows 'typing…' before each message".
- **A Save button for each card**, which sends only that card's section (§2).
- **A Test button** (§3).
- At the bottom of the page: "Last changed by {updated_by_name} on {updated_at}".

---

## 2. Save: `PUT /api/settings/messaging/`

Send one section or both. **Keys you leave out keep their saved value**, so each card can save on its own.

```json
{
  "sms": {
    "endpoint": "https://sms.example.com/api/v1/sms",
    "api_key": "new-key-typed-by-the-admin",
    "nt_sender_id": "SkillShikshya",
    "ncell_sender_id": ""
  }
}
```

```json
{
  "whatsapp": {
    "endpoint": "https://wa.example.com/send",
    "api_key": "",
    "api_key_clear": false,
    "delay_ms": null
  }
}
```

### Rules for each key

| Key | Sent as | Effect |
|---|---|---|
| `endpoint` | `"https://…"` | Saved. Must start with `https://`. |
| `endpoint` | `""` | Removes the saved one, so the server's endpoint is used. |
| `api_key` | `"…"` (not blank) | Saved, encrypted. It replaces the saved key. |
| `api_key` | `""` or left out | **Keeps** the saved key. Send the input's value as it is: an empty input changes nothing. |
| `api_key_clear` | `true` | Removes the saved key, so the server's key is used. Don't send it together with a new `api_key`. |
| `nt_sender_id`, `ncell_sender_id` (SMS) | `"…"` / `""` | Saved. Blank means the server's value. At most 30 characters: letters, numbers, spaces, `.`, `-`, `_`. |
| `delay_ms` (WhatsApp) | `0`–`60000` | Saved. |
| `delay_ms` (WhatsApp) | `null` | The server's value is used. |

**Response:** `200` with the same body as `GET` (§1). Use it to refresh the form, and **empty the API key input** afterwards.

### Errors

The response is `400`, with errors nested by section, like any DRF form:

```json
{ "sms": { "endpoint": ["Use an https:// link."] } }
{ "sms": { "nt_sender_id": ["Use letters, numbers, spaces, dots, hyphens and underscores."] } }
{ "sms": { "api_key": ["An API key can't have spaces in it."] } }
{ "whatsapp": { "delay_ms": ["Ensure this value is less than or equal to 60000."] } }
{ "whatsapp": { "api_key_clear": ["Enter a new key or remove the saved one, not both."] } }
{ "non_field_errors": ["Send the sms or whatsapp settings to save."] }
```

Show each error under its input.

---

## 3. Test: `POST /api/settings/messaging/test/`

This **sends one real message** to the number the admin types, and the provider charges for it. It uses the card's form **as typed, without saving it**, so an admin can try a new key before saving.

- Any key left out (or a blank `api_key`) falls back to the value in use.
- The test isn't stored in the message history.

```json
{
  "channel": "sms",
  "to": "9800000001",
  "text": "",
  "sms": { "endpoint": "https://…", "api_key": "typed-but-not-saved", "nt_sender_id": "SkillShikshya" }
}
```

| Key | |
|---|---|
| `channel` | `"sms"` or `"whatsapp"`. |
| `to` | **SMS:** a 10-digit Nepal mobile number (`+977` and spaces are fine). **WhatsApp:** a Nepal mobile number, or `+` and the country code for another country. Prefill it with the admin's own phone if you have it. |
| `text` | Optional, at most 1000 characters. Blank sends "This is a test message from the CRM Settings page, sent by {admin name}." |
| `sms` / `whatsapp` | Optional. The card's current form, in the same shape as §2. Send only the section for `channel`. |

### Answer: `200` in both cases

```json
{ "ok": true,  "ms": 812, "error": null, "provider_id": "sbat_1", "parts": 1, "cost": 0.6 }
{ "ok": false, "ms": 640, "error": "Refused (401): Invalid API key", "provider_id": "", "parts": null, "cost": null }
```

- **`ok: true`:** show "Sent in {ms} ms". For SMS, add "{parts} SMS, cost {cost}" when they aren't null.
- **`ok: false`:** show `error` in red. The words come from the provider, e.g. "Invalid API key" or "Low balance".
- If the provider didn't answer in time, `error` says "It may still have been sent". Ask the admin to check the phone before testing again.

**`400` errors:** the request was refused before anything was sent.

- `{"detail": "Fill in the endpoint and the API key."}`: the channel has no endpoint or key, either in the form or in use.
- `{"to": ["Enter a 10-digit Nepal mobile number."]}` (SMS), or `{"to": ["Enter a mobile number (+country code if not Nepal)."]}` (WhatsApp).
- `{"channel": [...]}` or a nested form error, as in §2.

**Disable the Test button while it runs.** A test can take up to about 35 seconds when the provider is slow.

---

## 4. What changes elsewhere

- **The sending screens show the channel as soon as an admin saves a working endpoint and key.** `GET /api/messages/channels/` → `sms.ready` / `whatsapp.ready` (see `frontend-sms-whatsapp.md` §1) now uses these settings. If you cache that call, refetch it after a save on this page.
- **Delivery reports are unchanged.** `delivery_reports` and the report address token still come from the server's `.env` only (`MESSAGE_WEBHOOK_TOKEN`). There is nothing for them on this page.
- **The old text is out of date.** The "SMS isn't set up on the server." / "WhatsApp isn't set up on the server." errors still apply when a channel has no endpoint or key. Admins can now fix that on this page, so tooltips can say "Set it up on Settings › SMS and WhatsApp" for admins.

## 5. Checklist

- [ ] Settings › SMS and WhatsApp page, admins only (hide it from others; the API returns 403).
- [ ] Two cards (SMS, WhatsApp), each with a status badge, inputs and its own Save button.
- [ ] Inputs bound to `saved`, with a placeholder or hint from `in_use` / `source` when blank.
- [ ] The API key input is never prefilled. A blank key keeps the saved one; "Remove saved key" sends `api_key_clear: true`.
- [ ] Field errors shown under their inputs, read from the nested `sms` / `whatsapp` error objects.
- [ ] A Test button that sends the card's form unsaved. It warns that it sends a real, charged message and shows `ok`, `ms`, `error` and the SMS parts and cost.
- [ ] Refetch `GET /api/messages/channels/` after a save.
