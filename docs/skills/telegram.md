# `huxley-skill-telegram`

Bridges Telegram into Huxley as a single shared transport for **voice calls** and **text messages**. One Pyrogram userbot session, one contacts whitelist, one auth context — both modes share the same `setup()`/`teardown()` lifecycle.

The voice-call half was the first consumer of `InputClaim` with a non-trivial `speaker_source`, proving out the "skill drives both directions of audio, framework provides the seat at the single microphone/speaker" design. The messaging half was the first real consumer of `inject_turn` for a non-timer use case — and the test case that surfaced the framework-level same-key inject drop-in-flight footgun (worked around at the skill layer with a per-sender debounce/coalesce buffer; see [Messaging](#messaging) below).

## What it does

### Calls

**Outbound**: User says "llama a mi hija". The LLM dispatches `call_contact(name="hija")`. The skill looks up the contact in the persona config, resolves the phone number to a Telegram user_id via the userbot, places a p2p call, and returns a `ToolResult` with `side_effect=InputClaim(...)`. The framework latches the mic and speaker to the skill at the turn's terminal barrier.

**Inbound**: When a contact calls grandpa's userbot, the skill announces the caller ("Te llama Juan Miguel.") via `ctx.inject_turn_and_wait` (`BLOCK_BEHIND_COMMS`; returns once the user has heard it) while the call still rings for the caller, then accepts it and starts the `InputClaim` to bridge audio both ways. Until 2026-10-14 it accepted first (an April 2026 test had a ~1 s late accept leave the peer's audio near-silent), so the caller sat in silence through the announcement; the heartbeats' `peer_mean_rms` show whether the late accept still costs audio. A caller who hangs up during the announcement is never answered. Nobody heard it within 30 s (the walkie away, T1.44): the skill declines the call rather than answer into nobody, and queues a "missed call" turn that waits until someone can hear it.

For the duration of either call:

- Every PCM chunk from grandpa's microphone (~50 ms at 24 kHz mono) is forwarded into the Telegram call via a Unix FIFO + `ffmpeg` subprocess.
- Every peer-audio frame py-tgcalls delivers is downsampled from 48 kHz stereo to 24 kHz mono (via a pure Python helper) and yielded to the framework's speaker queue.

When the claim ends — grandpa presses PTT, a medication reminder preempts, the peer hangs up, an error fires — the skill hangs up the Telegram call via `on_claim_end`. Peer hangup is detected via ntgcalls' `DISCARDED_CALL` event, which causes `peer_audio_chunks()` to exhaust naturally; the speaker pump sees the iterator end and closes the claim with `NATURAL`.

**UI surface during a call**: the skill sets `InputClaim.title=<contact_name>` so UI-capable clients can render "Hablando con Mario" as the status (huxley-web does; the ESP32 audio-only client ignores it). The orb on huxley-web also drives its animation from the real peer audio during `live` orb state, so the ring reacts to the other person's voice in real time. See `docs/protocol.md` for the `claim_started` wire payload.

**Single-slot policy**: while a call is active, a second inbound ring raises `ClaimBusyError` at the coordinator. The skill catches it and sends `reject_call` to the peer (they get a BUSY signal). The existing transport-level `_active_user_id` check is still the first line of defense; `ClaimBusyError` is defense in depth.

**Calling again after a refusal** (2026-12-08): py-tgcalls keeps an outgoing call's key-exchange state until the peer answers, so a dial Telegram refuses (`USER_PRIVACY_RESTRICTED`, the contact's settings) left it behind, and every later dial to that person reused it and failed with `DH_G_A_HASH_INVALID` until a restart. The transport now drops that leftover state before each dial and after a failed one (`telegram.transport.stale_call_state_cleared when=before_dial|after_failure`), never the state of a call ringing in.

**Claim-end narration**: on `NATURAL` claim end (peer hangup), the skill fires `inject_turn("la llamada con X terminó")` via `asyncio.create_task` — it cannot await inline because `on_claim_end` runs inside the FocusManager's actor callback chain; awaiting `inject_turn`'s `fm.wait_drained()` from there would deadlock on `Queue.join`. The `create_task` defers the inject to the next event-loop tick when the FM is idle. Fire-through (vs. queue) is guaranteed by the framework's `is_ended`-gated inject check — see [the focus-plane decisions ADR](../decisions.md#2026-04-24--post-smoke-test-fixes-to-the-focus-plane-is_ended-gate-playback-drain-wait-idle-inject-during-claim-claim-title-for-ui).

### Messaging

**Outbound**: User says "manda un mensaje a mi hija diciéndole que ya almorcé". The LLM dispatches `send_message(name="hija", text="Ya almorcé.")`. The skill validates the contact, validates the 4096-char Telegram cap, resolves the phone to a user_id, and calls `transport.send_text()`. Returns `{ok: true, contact, chars, sent_at}` so the LLM can confirm to the user.

**Inbound (proactive inbox)**: A Pyrogram `MessageHandler` (filters: `private & incoming` — the `incoming` filter is critical, otherwise every outbound `send_text` echoes back into the handler and triggers a feedback loop) is registered in the same `_wire_handlers` pass that wires the call observers, **before** `app.start()` so messages arriving in the first seconds aren't missed. Each inbound message is appended to a per-sender debounce buffer (`InboxBuffer`); the buffer fires `inject_turn(NORMAL, dedup_key=msg_burst:<user_id>)` after a configurable debounce window (default 2.5s) elapses with no further messages from that sender. Burst-y conversations ("hola"/"papá"/"¿estás?") collapse into ONE inject ("hija te envió 3 mensajes: '...', '...' y '...'") rather than three competing announcements.

`NORMAL` priority queues behind active calls (Stage 2b focus-plane behavior), so an inbound message during a phone call doesn't interrupt the call; it fires when the call ends.

**While nobody listens (T1.44)**: an announcement waits for a client that can hear it, with no expiry (a message stays worth saying while unread; the skill never marks messages read). The flush awaits its outcome (`inject_turn_and_wait`), so while one announcement for a sender waits, that sender's later messages gather in the buffer and follow as one more announcement once it is heard: a weekend away is two announcements per sender, not one per burst. Burst announcements carry no `dedup_key`: while waiting, a second burst under the same key would replace the first one unheard. The backfill waits with no expiry too.

**Backfill on connect**: On startup with `inbound.enabled`, the skill walks `get_dialogs()` for whitelisted contacts with non-zero `unread_messages_count`, fetches up to `backfill_max` (default 50) recent unread messages within the `backfill_hours` window (default 6h), groups them per-sender, and fires one summary inject ("Mientras no estabas, llegaron mensajes nuevos: hija (3) y hijo (1). ¿Te los leo?"). Closes the "server crashed at 3am, missed daughter's 4am 'are you ok?'" silent-loss gap that's particularly bad for a blind user with no notification surface.

## Tools

- **`call_contact(name: str)`** — place a call to the named contact. `name` is lowercased + whitespace-stripped before lookup, so user speech and persona config don't need to match case. Returns `{ok: true, contact: <name>}` on success; otherwise `{ok: false, error: "..."}` with an LLM-facing Spanish message explaining the failure ("no tengo a X en la lista", "no pude conectar la llamada").

- **`send_message(name: str, text: str)`** — send a Telegram text message. Same name normalization as `call_contact`. Validates the 4096-char per-message cap with a Spanish-friendly error ("muy largo, acórtalo o divídelo"). Returns `{ok: true, contact, chars, sent_at}` (UTC ISO-8601 timestamp, second precision); the LLM uses these to confirm or recover.

## Why a skill-side debounce buffer (and not just `dedup_key`)

The framework's `inject_turn(dedup_key=...)` collapses pending duplicates in the queue (last-writer-wins) but **silently drops** same-key calls that arrive while one with that key is already firing (`coordinator._current_injected_dedup_key`). For burst-y messaging this means the user hears the first message and silently loses the rest — a real safety gap.

The `InboxBuffer` (in `server/messaging`, shared with the [WhatsApp skill](whatsapp.md)) solves this at the skill layer:

- **Per-sender state stays resident through the flush**, not popped before the task is spawned. Messages arriving during a flush append into the same state.
- **Post-flush hook**: when the in-flight flush completes, if any messages accumulated during it, a fresh debounce timer schedules a follow-up burst.
- **Result**: every message is announced exactly once, in coalesced batches sized by the user's typing cadence. No drops, no duplicate parallel announcements, no "next burst silently lost because the first burst's inject was still narrating."

Until T1.44 the inject also carried `dedup_key=msg_burst:<user_id>` as a seatbelt against two flushes racing. Since turns wait for a listener that key would make a later burst replace an earlier one still waiting, unheard, so it is gone; the buffer's `flushing` flag already keeps a sender to one flush at a time.

## Persona config

The `skills.telegram:` block in `persona.yaml`:

```yaml
skills:
  telegram:
    contacts:
      hija: "+57 300 000 0081"
      hijo: "+573001234567"
    inbound:
      enabled: true # listens for incoming calls AND messages
      auto_answer: contacts_only # "contacts_only" | "all" | false
      unknown_messages: drop # "drop" | "announce" — symmetric with auto_answer
      debounce_seconds: 2.5 # per-sender coalesce window for inbound bursts
      backfill_hours: 6 # 0 disables; window for unread-on-connect backfill
      backfill_max: 50 # 0 disables; cap on backfill messages per session
```

Real contacts go in `contacts.json` in the persona's data dir (`server/personas/<persona>/data/`, gitignored), not in `persona.yaml`: the skill merges the file over this map (the file wins on a name), and `add_contact` writes there. A public persona file holds no real number.

### Credentials (`api_id`, `api_hash`, `userbot_phone`)

These are secrets — they don't go in `persona.yaml`. Drop them in `<persona>/data/secrets/telegram/values.json` (perms `0700` on the dir, `0600` on the file):

```json
{
  "api_id": "12345678",
  "api_hash": "abcdef0123456789abcdef0123456789",
  "userbot_phone": "+57..."
}
```

Resolution priority (first match wins):

1. `<persona.data_dir>/secrets/telegram/values.json` — the canonical path.
2. `HUXLEY_TELEGRAM_API_ID` / `HUXLEY_TELEGRAM_API_HASH` / `HUXLEY_TELEGRAM_USERBOT_PHONE` env vars — pre-T2.8 fallback, kept for transition.
3. `api_id` / `api_hash` / `userbot_phone` in `persona.yaml` — dev/test only; do not use in production.

Missing or wrong-type values are soft-fails — the skill registers but `call_contact` / `send_message` return LLM-facing errors explaining the gap.

- **`api_id` / `api_hash`** _(required)_ — Telegram application credentials. Create once at [my.telegram.org/apps](https://my.telegram.org/apps) (see `docs/research/telegram-voice.md` for how to fill the form).
- **`userbot_phone`** _(optional except first run)_ — phone number of the spare SIM the userbot signs in as. Consulted only on first startup; from then on the sqlite session file in the persona data dir authenticates silently. If the session is deleted, set this again and the SMS-code flow fires once.
- **`contacts`** _(optional)_ — static name → phone mapping baked into the persona config. Phones can be in any format; the skill normalizes (strips spaces, dashes, parens). Missing / empty / non-string values log a warning and get dropped. **Prefer `contacts.json` for mutable contacts** (see below).
- **`inbound.enabled`** — when true, eagerly connects at setup, builds the user_id→name reverse map, registers the call + message handlers, and runs the backfill pass.
- **`inbound.auto_answer`** — `contacts_only` (default) rejects unknown callers; `all` accepts; `false` disables inbound entirely.
- **`inbound.unknown_messages`** — `drop` (default, mirrors `contacts_only` for messages: spam vector mitigation) silently logs and drops messages from senders not in the contacts whitelist; `announce` surfaces them as `"un número desconocido"` (use only on locked-down deployments where the userbot's number is private).
- **`inbound.debounce_seconds`** — per-sender coalesce window. Long enough to absorb a typed-burst-then-pause; short enough to feel responsive. Bumping past ~5s starts to feel laggy.
- **`inbound.backfill_hours` / `inbound.backfill_max`** — bound the on-connect backfill. Set either to `0` to disable.
- **`default_country_code`** _(optional)_ — international prefix (e.g. `"+57"`, `"+1"`, `"+33"`) the skill prepends when `add_contact` receives a phone without a `+`. Surfaced in the `add_contact` tool description so the LLM passes the local digits as the user said them. When unset, bare digits get just `+` prepended and the validation regex enforces an explicit country code. Must match `/^\+\d{1,4}$/`; malformed values log a warning and behave as if unset. **Set this in any persona that ships for a specific country** — the skill cannot infer the user's country from context.

### Dynamic contacts (`contacts.json`)

In addition to the static `contacts:` block in `persona.yaml`, the skill loads **`<persona.data_dir>/contacts.json`** at startup and merges it on top (JSON wins on name collision). This file is the right place for contacts that change over time — family members added after initial setup, contacts added by voice, etc.

Format matches the YAML block — a flat JSON object of lowercase names to E.164 phones:

```json
{
  "nieta": "+573001234567",
  "médico": "+573000000074"
}
```

The file is written atomically by the skill whenever `add_contact` or `remove_contact` is called. You can also edit it directly while the server is stopped; changes are picked up on next startup.

**Tools exposed to the LLM** (all three are available via voice):

| Tool                       | What it does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `add_contact(name, phone)` | Adds or updates a contact. Writes to `contacts.json`. A number its country can't have (a digit missing or extra) is refused and nothing is saved; the result's `then` line says what came through and asks for it again, slowly (`telegram.add_contact.unclear`). On success `then` reads the saved number back, grouped like `phone_number`, ending "¿Está bien?". If `inbound.enabled`, attempts immediate user_id resolution (soft-fails if the person hasn't messaged the userbot yet).                                                                              |
| `remove_contact(name)`     | Removes a contact. If the contact was in `persona.yaml` (not `contacts.json`), it's removed for the current session only and will be restored on restart — the tool result includes a `note` the LLM reads to the user.                                                                                                                                                                                                                                                                                                                                                  |
| `list_contacts()`          | Returns the live contacts list.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `phone_number(name?)`      | Reads out a number digit by digit in groups (a Colombian mobile 3-3-4, the persona's `default_country_code` dropped), then offers to repeat it: the user's own (`userbot_phone`) for no name, "mi número", or his own name with or without "don" (the account's Telegram first and last name, `get_me` at connect), else a saved contact's. The name decides, not the model: asked as "el número de Don Rafael Ruiz", a my-number-only tool was passed over for `list_contacts` (2026-10-14). Logged `telegram.phone_number who=`.                                       |
| `read_messages(name?)`     | His latest Telegram messages from contacts (never unknown numbers), read or not, from the last seven days, newest first, at most six (three per chat), each with who, when in his time ("hoy a las 10:15", "ayer", "el lunes"; skill config `timezone`) and the text; the model reads them as they are. With a name (first names work), only that contact's. None: "No tienes mensajes de tus contactos en los últimos siete días." Logged `telegram.read_messages` and `telegram.transport.recent_messages`. Added 2026-10-14 after "¿qué mensajes tengo?" had no tool. |

**Phone validation**: only digits and a leading `+` count. With a `default_country_code`, digits without `+` are that country's unless they already carry its code, so an extra digit is refused instead of passing as another country's number; `+` with 10 or fewer digits and no code gets the code too (the model's old "+3104567891" habit); `+` with more is taken as given (another country, "+34..."). Without a default, just `+` is prepended. Then the number must match `+\d{7,15}` and be a real number in its country's numbering plan (`phonenumbers.is_valid_number`: lengths and prefixes). The shape check alone let a ten-digit mobile through as +57 with two digits gone (T1.58, 2026-11-08).

**The read-back is the skill's, not the model's**: the tool asks the model for the digits exactly as the user said them and returns the confirmation as a say-exactly line built from what was stored. Before T1.58 the persona told the model to read the `phone` field back itself, and it garbled the digits ("más siete tres dos..."), so a wrong number sounded no worse than a right one.

**Resolving a number** (2026-10-14): a phone number comes from pyrogram's peer cache when known; otherwise the transport imports it into the account's Telegram contacts (`contacts.importContacts`, saved under the walkie's name for that person, as the Telegram app does when you add a contact), logged `telegram.transport.contact_imported` or `contact_not_found`. It never uses `contacts.ResolvePhone` for a number: that call is rate-limited hard (the day's restarts got `FLOOD_WAIT` 2696 s and grandpa couldn't call a contact the walkie had the exact number for). An imported person stays his contact, so later starts find them in the cache. Someone not on Telegram, or who lets only people they have saved find them by number, isn't returned; they become reachable once they write to him.

**Contacts found later** (2026-12-08): the reverse map that names incoming senders and callers is built at startup, and a contact Telegram couldn't find then used to stay "unknown" until the next restart: that evening a contact's messages were dropped (`telegram.inbound.unknown_dropped`) minutes after he wrote and a message to him went through. Now a contact joins the map whenever he resolves: a call or message to him (`telegram.inbound.contact_learned via=call|message`), or his own message or call. Before dropping an unknown sender, the skill looks up the contacts still unresolved: the peer cache every time (pyrogram stores whoever writes), Telegram itself (an import) at most every 10 minutes so a stranger writing over and over can't run the account into a rate limit (`telegram.inbound.rematch asked_telegram= learned= matched=`). Once he is known, `read_messages` finds his earlier messages too.

**His Telegram contacts first** (2026-10-14): at connect the transport reads the account's contact list once (`get_contacts`, logged as `telegram.transport.contacts_loaded count= with_phone=`). Pyrogram stores every user an request returns, so a number in that list (his phone's address book, once the Telegram app on his phone has synced it) resolves from the cache with no `contacts.ResolvePhone`, even for people who only let their contacts find them by number. ResolvePhone is rate-limited: a few server restarts in one morning got `FLOOD_WAIT` 2696 s, since every restart re-tries each unresolved contact. After a rate limit the reverse map stops asking Telegram and takes the rest from the cache only (`resolve_cached`), so a contact it already knows is still recognised (`telegram.inbound.resolve_rate_limited wait_s= skipped=`).

## Startup and the session lock

Pyrogram keeps the session file (`<persona.data_dir>/huxley_userbot.session`, SQLite) write-locked for as long as a client runs: it only commits on stop. A second client on the same session fails to open it with `database is locked` until the first one stops.

- **Retry**: `TelegramTransport.connect()` retries on that error with backoffs of 0.2, 0.5 and 1.0 s (about 6.5 s in all: each attempt also waits out pyrogram's 1 s SQLite busy timeout). Each attempt builds a fresh pyrogram `Client` + `PyTgCalls` pair and closes what a failed attempt opened: PyTgCalls marks itself running before pyrogram opens the session, so a PyTgCalls whose start failed can never start again (`PyTgCallsAlreadyRunning`, the 2026-10-12 restart incident). A pair whose pyrogram client had already started is stopped, not just disconnected. Look for `telegram.session_db_lock.retry`, `telegram.transport.discarded_failed_client` (or `telegram.transport.discard_failed` if the cleanup itself raised) and `telegram.session_db_lock.exhausted`.
- **Who held the lock**: on 2026-10-12, a server process that was still shutting down. A new server now waits for the old one on the same port to exit (see [architecture](../architecture.md#runtime-topology)), and a same-persona reload stops the old app before starting the new one, so neither should reach the retry any more.
- **If it still fails**: the framework disables the skill (`skill.setup_failed`) and the persona runs without it. `call_contact`, `send_message` and the contact tools answer with an error the model apologizes for, and inbound calls and messages are not received, until the persona reloads or the server restarts.

## Architecture — how the audio actually flows

See `docs/research/telegram-voice.md` §"Bidirectional live-PCM on p2p" for the full spike story and every gotcha. Short version:

```
┌─────────────────┐   24k mono PCM      ┌───────────────────────────┐
│ grandpa mic     │  (50ms chunks)     │  TelegramTransport        │
│  → on_mic_frame │────────────────────▶│  .send_pcm()              │
└─────────────────┘                    │   │ queue to writer thread │
                                       │   ▼                        │
                                       │  OS thread writes PCM to   │
                                       │  FIFO (/tmp/huxley_comms_  │
                                       │  mic_<pid>.pcm, O_RDWR,    │
                                       │  silence-prefilled)        │
                                       │   │                        │
                                       │   ▼                        │
                                       │  ffmpeg subprocess         │
                                       │  (spawned by ntgcalls via  │
                                       │  MediaSource.SHELL) reads  │
                                       │  FIFO, pipes to ntgcalls   │
                                       │   │                        │
                                       │   ▼                        │
                                       │  ntgcalls → WebRTC → peer  │
                                       └───────────────────────────┘
                                                     │
                                                     │ 48k stereo PCM
                                                     ▼
                                       ┌───────────────────────────┐
                                       │ peer audio → stream_frame │
                                       │ handler (48k stereo)      │
                                       │   │                        │
                                       │   ▼                        │
                                       │ downsample_48k_stereo_to_  │
                                       │ 24k_mono() (pure Python:   │
                                       │ decimate by 2 + avg L/R)  │
                                       │   │                        │
                                       │   ▼                        │
                                       │ asyncio.Queue(maxsize=500)│
                                       │   │                        │
                                       │   ▼                        │
┌─────────────────┐   24k mono PCM      │  peer_audio_chunks()       │
│ grandpa speaker │◀────────────────────│  async generator           │
│ (speaker_source │                     └───────────────────────────┘
│  on InputClaim) │
└─────────────────┘
```

The pattern is shaped by five spike-learned gotchas — see the research doc for the forensics. In brief: p2p-private calls (positive user_id) are incompatible with `ExternalMedia.AUDIO` + `send_frame`, with `MediaStream(fifo_path, ...)` (ffprobe hangs on the FIFO), with a `Stream.speaker=...` sink (that slot is an input source, not a capture sink), and with `record()` at 24 kHz mono (returns zero-filled frames — an ntgcalls resampler bug). The recipe above avoids all of them.

## Package pins

```toml
dependencies = [
    "huxley-sdk",
    "kurigram>=2.2,<3",    # mainline pyrogram 2.0.x is missing GroupcallForbidden
    "py-tgcalls==2.2.11",
    "ntgcalls>=2.2.1b2",   # earlier versions have ntgcalls#44 (PacedSender bug)
    "tgcrypto",            # speeds up MTProto; optional but recommended
    "huxley-messaging",    # contacts, phone numbers, InboxBuffer; shared with the WhatsApp skill
]
```

## Not yet implemented

- **Reconnect after a failed startup**: if the connect in `setup()` fails (network down at boot, Telegram outage), the skill is disabled until the next reload or restart. Catching that in `setup()` and reconnecting in the background would keep the contact tools working and bring inbound back on its own.
- **Multiple concurrent calls** — transport enforces a single-call invariant. Second `call_contact` during an active call would currently fail inside `place_call` with a clean `TransportError`; a better shape would be to end the previous one first (opinion: probably not what grandpa wants either way — he'd get double-billed in mind-space).
- **Contact disambiguation** — two contacts named "hija" → only the last-loaded wins. Fine for v1 (unlikely with the target user), but might want a "did you mean…" flow later.
- **`read_unread` / `reply_to_last` tools** — deferred from T1.11 v1. The LLM can already say "Carlos te dijo: '...', ¿quieres responder?" from the inject preview and call `send_message`. Add these only if real usage shows the preview is insufficient.
- **Voice-note send (`send_voice_note`)** — needs mic-claim coordination; will require an `AudioStream`/InputClaim shape decision separate from text messaging.
- **Voice-note receive** — currently the inbound handler ignores non-text messages (stickers, photos, voice notes). Voice notes likely want either Whisper transcription server-side ("hija te envió un mensaje de voz que dice: ...") or playback as an `AudioStream` side-effect; locked design pending.
- **MESSAGE_THREAD UI view** — soft-blocked on T2.5. Voice-only path doesn't need it; tap-to-open-thread plus inbox LIST view land as a follow-up after the skill UI plane ships.

## Persona constraints this skill respects

See [`docs/skills/README.md`](./README.md#persona-constraints--what-your-skill-should-respect) for the constraints framework.

- **`never_say_no`** — the error messages the tool returns are LLM-facing prompts, not literal speech. The persona's `never_say_no` constraint applies to how the LLM renders them. We give the LLM enough context ("contacto no encontrado; contactos conocidos: X, Y, Z") that it can offer an alternative ("¿quieres llamar a Y?") instead of a raw refusal.
