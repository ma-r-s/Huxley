# huxley-whatsapp

Links **one person's** WhatsApp account to Huxley as a linked device and serves
its 1:1 messages on localhost, for the WhatsApp skill. A small Go service with
its own module, on [hypermeow](https://github.com/polymorfa/hypermeow) (a fork of
whatsmeow, MPL-2.0). No cgo.

Voice calls are not in it yet: `/health` says `"calls": false` and every `/calls`
route answers 501 `{"error":"calls_off"}`.

## Run

```bash
cd server/whatsapp
go test ./...
go build -o huxley-whatsapp ./cmd/huxley-whatsapp
./huxley-whatsapp serve --dir DIR --listen 127.0.0.1:8775

# for the Orange Pi
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath \
  -ldflags "-s -w -X main.version=$(git rev-parse --short HEAD)" \
  -o huxley-whatsapp ./cmd/huxley-whatsapp
```

It refuses any address that is not loopback, and a second copy on the same DIR.
The systemd user unit is `scripts/pi/huxley-whatsapp.service`.

DIR (0700, files 0600) holds:

| File          | What                                                                    |
| ------------- | ----------------------------------------------------------------------- |
| `session.db`  | the linked device, in the library's own schema. Without one the service stays up and says `"paired": false` |
| `messages.db` | the last 14 days of 1:1 messages                                        |
| `token`       | the bearer token, made on the first start                               |
| `web_version` | the last WhatsApp Web version that was looked up                        |
| `lock`        | held while the service runs                                             |

## API

JSON. `Authorization: Bearer <token>` everywhere but `/health`. Phones are E.164
with the plus, times UTC ISO-8601. Errors are `{"error": code}`.

| Route                          | Answer                                                                                     |
| ------------------------------ | ------------------------------------------------------------------------------------------ |
| `GET /health`                  | `{"paired","connected","me":{"phone","name"}\|null,"version","calls"}`                     |
| `GET /resolve?phone=`          | `{"phone","on_whatsapp"}`                                                                  |
| `POST /messages` `{"to","text"}` | `{"id","sent_at"}`                                                                       |
| `GET /messages?phone=&hours=168&limit=50` | `{"messages":[...]}`, newest first                                              |
| `GET /messages/{id}/audio`     | the voice note, downloaded when asked                                                      |
| `GET /events`                  | WebSocket: `message`, `connection`, `logged_out`, one object per frame                     |

400 `bad_phone`, `bad_json`, `empty_text`, `text_too_long`, `bad_query`; 401
`unauthorized`; 404 `not_on_whatsapp`, `not_found`; 502 `whatsapp_error`; 503
`not_connected`; 504 `timeout`. After a 504 on a send the message may still
arrive: the answer got lost, not necessarily the message.

A message is `{"id","phone","name","kind","text","seconds","sent_at","from_me","read"}`.

- `phone` and `name` are the other person's, whoever wrote it. The name is the
  address book's, else the one they gave themselves, else `""`.
- `kind` is `text`, `voice`, `image`, `video`, `document`, `sticker` or `other`
  (a place, a contact, a poll, an audio file that is not a voice note). `text` is
  the caption of a photo or a video, and the caption or file name of a document.
- `read`: theirs was opened on the person's phone; ours was read by them.

`/events` starts with the current `connection`. A message sent from the phone
comes with `from_me: true`; one sent through `POST /messages` is listed but not
announced. Messages that arrived while the service was off are announced when it
reconnects, with their own `sent_at`. A client 256 events behind is cut off.

## What it leaves alone

Groups, status posts, broadcast lists, channels and bots are neither stored nor
logged. It never sends read receipts or presence, so the person's phone keeps
notifying and nobody sees them online because of Huxley. (The library does
confirm delivery to the server, as "inactive", which WhatsApp does not show.)
Reactions, votes and view-once media are not messages here. An edit or a deletion
changes the stored message without an event.

Senders that WhatsApp identifies only by an opaque id (LID) are turned into their
phone. When WhatsApp gives no phone for one, the message is dropped and
`whatsapp.message_unresolved` says so.

## Connection

WhatsApp refuses old web versions (405), the one built into the library included.
Before every connection the current one is looked up at web.whatsapp.com; if that
fails, the last one found is used.

It reconnects by itself, waiting longer each time: from 2 s to 2 min after a
drop, 2 min to 1 h after "client outdated", 1 h or more after a ban. When the
phone unlinks the device it says `logged_out` and stays up unpaired.

## Logs

One JSON line per event on stderr, never with message text, names or full phone
numbers (`phone_tail` is the last two digits).

| Event                                                                | When                                                   |
| -------------------------------------------------------------------- | ------------------------------------------------------ |
| `whatsapp.serving`, `.stopping`, `.not_paired`                       | the process                                            |
| `whatsapp.web_version`, `.web_version_lookup_failed`                 | before each connection                                 |
| `whatsapp.connected`, `.disconnected`, `.ping_failed`, `.reconnect`  | the link; `reconnect` has the cause and the wait       |
| `whatsapp.client_outdated`, `.login_refused`, `.banned`, `.replaced`, `.logged_out` | WhatsApp said no                        |
| `whatsapp.history`, `.offline_sync`                                  | what came on linking, and on reconnecting              |
| `whatsapp.message_in`, `.message_edited`, `.message_revoked`         | `kind`, `from_me`, `chars`, `age_s`                    |
| `whatsapp.message_unresolved`, `.undecryptable`                      | a message that could not be delivered to Huxley        |
| `whatsapp.send`, `.send_failed`, `.audio`, `.audio_failed`, `.resolve_failed` | requests, with `code` and `ms`                |
| `whatsapp.events.*`, `whatsapp.http.unauthorized`                    | clients                                                |
| `whatsapp.lib`                                                       | the library's own warnings, without their arguments    |
