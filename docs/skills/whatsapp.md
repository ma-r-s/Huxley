# Skill: whatsapp (`huxley-skill-whatsapp`)

WhatsApp for the user, over a small service that runs next to Huxley and holds the account. It does what [telegram](telegram.md) does for messages, plus voice notes. Calls are not available yet.

A persona enables WhatsApp **or** Telegram. The tools have the same names and wording, so one can take the other's place.

## What the user gets

- **"Manda un mensaje a mi hija diciéndole que ya almorcé"**: sent as a normal WhatsApp text.
- **"¿Qué mensajes tengo?"**, **"¿me escribió Marta?"**: the latest from his contacts, newest first, with who and when, in the last seven days.
- **"Pon el mensaje de voz"**: the latest voice note plays. When it ends he hears who it was from and is asked if he wants to reply.
- **A message comes in**: one short line, *"Te escribió Marta por WhatsApp, ¿te leo el mensaje?"*, and the words if he says yes. A voice note: *"Marta te mandó un mensaje de voz de 12 segundos por WhatsApp, ¿te lo pongo?"*.

Only saved contacts are announced or read. A stranger's message is logged (the last four digits of the number) and nothing is said.

## Tools

| Tool | What it does |
| --- | --- |
| `send_message(name, text)` | Prepares a text, up to 4096 characters, and returns the question to ask: «Le escribo a Marta: ya almorcé. ¿Lo mando?». Never sends. `name` is the contact, also as "mi hija Marta"; "la esposa de Marta" is nobody he saved. |
| `confirm_send(name, answer)` | Sends what was just read out, on a plain yes. Otherwise it asks again or stops, logged `whatsapp.send_held why=`: `nothing_ready` (no question, or over 3 min old), `other_contact`, `not_answered` (sooner than the question takes to say: the model answering itself), `unclear` (anything but a yes), `said_no`, `already_sent`. `send_message` also holds `one_at_a_time` (two in one breath). With the instructions alone, the model sent one of three unasked (2026-12-13). While a message waits for his yes, no news is announced: one "sí" must not answer two questions. |
| `read_messages(name?)` | Up to six messages from the last seven days, read or not; three per person unless he asked for one person. A photo, video or document is named, with its caption, never described. |
| `play_voice_message(name?)` | Plays the latest voice note (of that person, or of anyone). It is fetched and decoded with `ffmpeg` before the model speaks, so a note that can't be played is an answer, not a silence. A press or a reminder pauses it; it goes on from two seconds before. |
| `add_contact(name, phone)` | Saves a number, checked against its country's numbering plan, and reads back what was saved. |
| `remove_contact(name)` | Removes a contact. |
| `list_contacts()` | The saved names. |

A persona runs this skill or Telegram's, never both: they offer the same tool names, and the registry refuses the second.

## Incoming messages

1. A sender's messages are gathered until they pause for `debounce_seconds`.
2. They join everything the user hasn't been told about, and **one** announcement covers it all. It waits for someone who can hear it, with no expiry, at `NORMAL` priority: behind the turn in progress, so never over the user's own question or its answer.
3. When he has heard it, the message ids are written to storage (`announced`). A restart never says them again.

**One announcement, not one per burst.** On a phone that connects only while he holds its button, announcements wait for his next press, sometimes for hours. The Telegram skill queues one turn per burst with no `dedup_key`, which there would be a string of sentences after his answer. Here a newer announcement takes the waiting one's place (`dedup_key`) and covers its messages too. Nothing is lost by that: a message stays in the skill's list until an announcement that names it was `DELIVERED`. If the framework gives up on one (`DROPPED` after five tries), it is said again ten minutes later.

**What came while nobody was listening** (Huxley was off, the service was down, or an announcement never found a listener before a restart) is found each time the event stream opens or WhatsApp reconnects: his contacts' messages of the last `backfill_hours` that are not marked read and were never announced. It joins the same single line. On the very first start there is no record of what he has heard, so only the last six hours count as new.

## When WhatsApp isn't there

`setup` never fails because of the service. A supervised task keeps trying to open its event stream (1, 2, 5, 10, 30, then every 60 s) and reads the token again on every try. Meanwhile each tool answers with one line to say:

| State (`whatsapp.state`) | What he hears |
| --- | --- |
| `down` (nothing answers) | «Ahora mismo no puedo usar WhatsApp. Prueba otra vez en un rato.» |
| `not_connected` | «WhatsApp no tiene conexión en este momento. Prueba otra vez en un rato.» |
| `unlinked` (never paired, or logged out) | «Tu WhatsApp se desvinculó. Alguien tiene que volver a vincularlo conmigo.» |
| `unconfigured`, `unauthorized` (token missing or refused) | «WhatsApp todavía no está configurado conmigo. Alguien tiene que hacerlo.» |

"No tienes mensajes" is said only after checking that WhatsApp is linked and connected. A send that timed out may have gone out: he is told so and asked whether to send it again. The skill never resends by itself.

The user is not told on his own that the account was logged out; the log has it as a warning (`whatsapp.state state=unlinked`).

WhatsApp also logs a linked device out when its own app isn't used for about 14 days. His phone opens it every 4 days by itself ([`hotspot-keeper`](../../clients/hotspot-keeper/README.md#whatsapp-stays-linked)).

## Config

```yaml
skills:
  whatsapp:
    url: http://127.0.0.1:8775     # default
    timezone: America/Bogota       # when his messages came; default UTC
    default_country_code: "+57"    # for numbers he gives without one
    # debounce_seconds: 2.5        # how long a sender's burst is gathered
    # backfill_hours: 168          # how far back unheard messages are said; 0 turns it off
    # backfill_max: 50
    # calls: false                 # not available yet
    # incoming_calls: false        # not available yet
```

A value that makes no sense is logged (`whatsapp.config_invalid keys=`) and its default used.

**Token**: `<persona data dir>/secrets/whatsapp/values.json` (directory `0700`, file `0600`), the same token the service was given:

```json
{ "token": "..." }
```

**Contacts**: `<persona data dir>/contacts.json`, the file the Telegram skill uses: a flat JSON object of lowercase names to phones with `+` and country code. It is read at startup; `add_contact` and `remove_contact` write it.

```json
{ "marta": "+573001234567" }
```

`ffmpeg` must be installed, as for the radio.

## The service

The skill speaks this contract and knows nothing else about WhatsApp. Every request carries `Authorization: Bearer <token>`; phones are E.164 with `+`; times are UTC ISO-8601.

- `GET /health` -> `{"paired", "connected", "me", "version", "calls"}`
- `POST /messages {"to", "text"}` -> `{"id", "sent_at"}`; 400; 404 `{"error": "not_on_whatsapp"}`; 503 `{"error": "not_connected"}`; 504
- `GET /messages?phone=&hours=168&limit=50` -> `{"messages": [{"id", "phone", "name", "kind", "text", "seconds", "sent_at", "from_me", "read"}]}`, newest first. `kind` is `text`, `voice`, `image`, `video`, `document`, `sticker` or `other`.
- `GET /messages/{id}/audio` -> the voice note, `audio/ogg`
- `GET /events` (WebSocket) -> `{"type": "message", "message": {...}}`, `{"type": "connection", "connected"}`, `{"type": "logged_out"}`, and call events, which the skill logs and ignores

When a page of `/messages` for everyone comes back full, strangers may have pushed a contact's message out of it, so the skill asks again contact by contact.

## Log events

This skill and the service log no message text and no whole phone number; names and message ids, yes. The runtime's own log does hold tool arguments and transcripts, as for every skill.

| Event | When |
| --- | --- |
| `whatsapp.state` (`state`, `was`) | The link to WhatsApp changed. A warning unless `up`. |
| `whatsapp.message_in` (`contact`, `kind`, `ignored`) | Every incoming message; `ignored` says why it won't be announced: `from_me`, `unknown_sender`, `announced`, `pending`, `old`. |
| `whatsapp.announcing`, `whatsapp.announced` (`outcome`, `left`) | An announcement was queued, and what became of it. |
| `whatsapp.catch_up` (`seen`, `fresh`), `whatsapp.catch_up_failed` | The look at what came meanwhile. |
| `whatsapp.sent`, `whatsapp.tool_failed` (`tool`, `why`, `said`) | A send, and any tool the service failed, with the line he was told. |
| `whatsapp.voice_ready`, `voice_started`, `voice_stopped` (`at_s`, `of_s`), `voice_undecodable` | A voice note. |

## Known limits

- `play_voice_message` plays only the latest note. Two in a row from one person: the first can't be played.
- A voice note is not transcribed, so `read_messages` says only that there is one and how long it is.
- A number is matched as it was saved. Where WhatsApp's own form of a number differs from the dialled one (Mexico, Argentina), a contact's message would count as a stranger's.
- Messages are not marked read on WhatsApp.

## Tests

```bash
uv run --package huxley-skill-whatsapp pytest server/skills/whatsapp/tests
```

They run against a fake service on localhost (`tests/fake_service.py`), the contract above with its failures. The voice-note tests use the real `ffmpeg` and are skipped without it.
