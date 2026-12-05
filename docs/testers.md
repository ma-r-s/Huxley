# Testers on TestFlight (T1.60)

**Status**: `proposal` (2026-12-05, critic pass folded in). Blocked on Mario's four calls below; everything else is ours.

## The goal

A stranger in San Francisco (technical, English-speaking, sighted) gets a message from Mario, installs Huxley from TestFlight, and within two minutes is talking to it. Within ten minutes they have hit the moments that show why it is hard to build and why it works, and they know the story behind it. Mario can see who used it, what broke and what it cost, and can add or cut a tester with one command. Grandpa's walkie never notices any of it.

Done looks like: the SF tester uses it unassisted, on cellular, and Mario reads what happened from logs, not from asking.

## Where we are (checked 2026-12-05)

| Fact                          | Evidence                                                                                                                                                                                      |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| An iOS app exists             | Capacitor 8 shell + native audio plugin, `clients/pwa/ios/`, bundle `com.marioruiz.huxley` (T1.27)                                                                                            |
| It can't ship as is           | Runs only in live-reload mode against the Mac; a bundled build would dial `ws://localhost/ws` (`useWs.ts:67-70`)                                                                              |
| **No paid Apple account**     | Every local provisioning profile expires 7 days after it's made: a free Personal Team. TestFlight needs the paid program                                                                      |
| Needs iOS 17 or later         | Resolved deployment target 17.0: iPhone XS and newer                                                                                                                                          |
| Built for iPhone and iPad     | `TARGETED_DEVICE_FAMILY = "1,2"`                                                                                                                                                              |
| UI already speaks English     | `clients/pwa/src/i18n/locales/{en,es,fr}.ts`                                                                                                                                                  |
| English personas exist        | `chief`, `librarian`, `buddy`, `basic`                                                                                                                                                        |
| One person per server process | `AudioServer` evicts a second client; data lives in `<persona>/data`; `vision.md`: "Not multi-user"                                                                                           |
| Cost per reply                | 204 replies in production logs: mean **$0.0053**, median $0.0027, p90 $0.0071, max $0.058                                                                                                     |
| Memory per server             | **~120 MB** RSS (production on the Pi)                                                                                                                                                        |
| OpenAI                        | One org, one project, no project limits, **$30/month org limit enforced**, Build tier. Credit and limit are org-wide: a tester in this org spends grandpa's money and can hit grandpa's limit |
| App icon                      | 1024 px, no alpha: store ready                                                                                                                                                                |

A 15-minute demo is about 30 replies: **~$0.16**. Twenty testers doing five sessions each: **~$16**.

## The shape

```
 iPhone (TestFlight app, typed invite code)
        |  wss://huxley-demo.ma-r-s.com  (Cloudflare tunnel)
        v
 huxley-demo gateway  (new ops package, server/demo/)
   - invite code -> that tester's port (a static map)
   - forwards only the messages the app needs to talk
   - refuses a tester over their daily cap, with a reason the app shows
        |
        v
 huxley-demo@<id>: one always-on huxley per tester (systemd template unit)
   own port, own personas dir, own data, own logs, Chief at boot
        |
        v
 OpenAI: a separate org, own credit, own enforced limit
```

Grandpa's Pi is not in this picture.

**Why one server per tester, not a multi-user server.** The framework is one person, one agent (`vision.md`), and every guarantee it makes (focus, eviction, session history, reminders) assumes it. A process per tester keeps all of that and needs **no runtime changes**: a process finds its personas from its working directory, so each tester gets `testers/<id>/personas/<name>/persona.yaml` rendered from the repo's file plus their own `data/`. The multi-user part lives in an ops package, as `huxley-watch` does.

**Why always on, not started on demand.** On-demand looked leaner but costs more than it saves: a cold process sends `hello` only after the persona boots and OpenAI connects, and the app gives up after 3 s without `hello` (`useWs.ts:55`), so the gateway would have to hold handshakes; a restart can wait 30 s on the instance lock; and stopping idle processes kills any reminder longer than the idle timeout. Always-on is 120 MB per tester (20 testers: 2.4 GB, a 4 GB VM) and an idle OpenAI session bills nothing. Past ~20 testers, revisit.

**Rejected:** making `AudioServer` multi-client (rewrites the core, contradicts the vision); per-tester hostnames (a tunnel edit per tester); sharing grandpa's server or OpenAI org (one tester away from taking him offline).

## Four calls only Mario can make

| #   | Call                           | Recommendation                                                                                                                                                                                                                                                                                | Why it's yours                |
| --- | ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------- |
| M1  | Apple Developer Program        | Enroll as an individual ($99/year, 1-2 days to approve). Seller shows as "Mario Ruiz"                                                                                                                                                                                                         | Money, your name on the store |
| M2  | Where the demo runs            | A 4 GB VM in US-West (Hetzner Hillsboro or DigitalOcean SFO, ~$10-25/month). SF latency, always on, nothing shared with grandpa                                                                                                                                                               | Money                         |
| M3  | Tester money                   | A **separate OpenAI org**, "Huxley Demo": its own key, $20 credit to start (a new org needs $5 bought to leave the free tier), **$50/month enforced**. A project inside grandpa's org would share his credit and his $30 limit. Per-tester cap $2/day (~380 replies), enforced by the gateway | Money, your OpenAI account    |
| M4  | Bend "not multi-user" this way | Approve one-server-per-tester as an ops layer, logged as an ADR; the framework itself stays single-user                                                                                                                                                                                       | It's the vision               |

Later, not blocking: a public feedback email for TestFlight (not a work address), and an App Store name if "Huxley" is taken.

## TODO

Owner: **M** Mario, **C** Claude. Size: S < 2 h, M half a day, L a day or more. **MVP** is what the first tester needs.

### A. Apple and TestFlight

- [ ] **A1** (M, MVP) Enroll in the Apple Developer Program (M1).
- [ ] **A2** (M then C, MVP, S) App Store Connect: register the App ID, create the app record (unique name, SKU, English). Mario makes one App Store Connect API key so every later upload is scripted.
- [ ] **A3** (C, MVP, M) `bun run ios:release`: refuses if `CAP_SERVER_URL` is set, builds `dist/` with the demo URL baked in, bumps the build number, archives with the paid team, uploads with the API key, prints the build's 90-day expiry.
- [ ] **A4** (C, MVP, S) Project hygiene: **iPhone only** (`TARGETED_DEVICE_FAMILY = 1`; reviewers often test on iPad, and a portrait-only iPad build fails upload validation); `ITSAppUsesNonExemptEncryption = false` (only HTTPS/WSS); `UIRequiredDeviceCapabilities` armv7 -> arm64; mic prompt as `InfoPlist.strings` (en, es) instead of one bilingual line; a privacy manifest if the first upload asks for one.
- [ ] **A5** (C writes, M submits, MVP, S) TestFlight test information: beta description, "What to test", feedback email, privacy policy URL, review notes with a working reviewer code and "hold the button to talk". The demo must stay up through review (1-2 days for the first build).
- [ ] **A6** (C, S) Testers added by email to one external group, not a public link: Mario decides who.

### B. The demo host

- [ ] **B1** (M pays, C sets up, MVP, M) The VM (M2): user units, uv, ffmpeg, the repo, a deploy script modelled on `scripts/pi/deploy.sh`.
- [ ] **B2** (C, MVP, M) `server/demo/` gateway.
  - Code to port from a static map. The app offers subprotocols `huxley.v1` and `code.<code>`; the gateway answers `huxley.v1` (WebKit drops the handshake otherwise) and never logs the code. A web view can't set headers on a WebSocket, and a query string lands in proxy logs.
  - Passes `?persona=` and `?lang=` (persona and language switches are reconnects), nothing else.
  - Forwards `ptt_start`, `ptt_stop`, `audio` (JSON and binary), `wake_word` (a press after any drop sends it; without it the button is dead), `reset`, `ping`, `client_event`, `list_sessions`, `get_session`, `delete_session`. Bounds frame size and rate. Drops everything else, one log line per type per connection. Without this filter a tester's connection has the `dev` role (no device token on these servers) and could install packages into the shared venv or restart.
- [ ] **B3** (C, MVP, M) `huxley-demo@<id>` template unit.
  - Runs the venv's `huxley` binary directly, not `uv run` (the cwd is outside the workspace, and parallel syncs race).
  - `HUXLEY_PERSONA=chief` and boot at start; otherwise the first persona alphabetically wins.
  - Its own port and working directory: `personas/<name>/persona.yaml` rendered at every start from the repo's file plus the tester's overrides, its own `data/`, `_shared` linked.
  - Overrides: `timezone` in **every skill that reads one** (the system skill's clock defaults to Bogotá, search to UTC, reminders has its own) and the news city, coordinates and units (New York and metric today).
  - Measure a persona switch over cellular against the app's 3 s `hello` watchdog.
- [ ] **B4** (C, MVP, S) Personas for testers: **Chief** (default), **Librarian** (gains timers, for moment 2 below), **Buddy**. An Abuelo demo is later: grandpa's persona is 1,227 lines tied to Spotify, Telegram and the walkie, so a demo copy is a rewrite.
- [ ] **B5** (C, MVP, S) A small public-domain library for Librarian from LibriVox (Sherlock Holmes, Pride and Prejudice, Alice).
- [ ] **B6** (M then C, MVP, S) The demo's OpenAI org and key (M3); budget alert emails at 50% and 80% on it.
- [ ] **B7** (C, MVP, S) Tunnel and hostname `huxley-demo.ma-r-s.com` with the `cf` CLI (one level under the zone: the free certificate doesn't cover `demo.huxley.ma-r-s.com`). `/health` 404 at the edge, as for the walkie.
- [ ] **B8** (C, MVP, S) Web search from the VM on day one: which search backends answer depends on the IP (from the Pi three returned nothing). Fallback ready before the first tester.
- [ ] **B9** (C, MVP, S) Uptime alert on the gateway: Beta Review needs the server up, and Mario should hear it's down before a tester tells him.
- [ ] **B10** (C, S) Check that the demo org's tier allows N idle Realtime sessions at once.
- [ ] **B11** (C, S) Deploys restart a tester's unit only while it's idle.

### C. Testers: in, out, and what they cost

- [ ] **C1** (C, MVP, M) `huxley-demo add <name> --city "San Francisco" --tz America/Los_Angeles`: renders the dir, starts the unit, prints an invite code and a ready-to-send message (TestFlight link, code, three lines on how to start, "iPhone XS or newer"). Also `revoke`, `list` (last seen, replies, minutes, $ today and total, errors) and `wipe` (deletes their data).
- [ ] **C2** (C, MVP, S) App: the first launch asks for the code (typed; mail apps drop custom-scheme links). A wrong or revoked code is shown and said, never a spinner.
- [ ] **C3** (C, MVP, S) Per-tester daily cap in the gateway: it sums the tester's `cost.response_done` lines over all their personas for their local day, refuses new connections over the cap, and closes an open one with a code the app turns into "that's today's limit, back tomorrow". The runtime's kill switch can't do this: it fires once per UTC day per persona and only disconnects, and the next press reconnects.

### D. The app for someone who can see

- [ ] **D1** (C, MVP, M) A tester build: demo URL; the workbench panels hidden (tweaks, diagnostics, logs, skill config, marketplace, restart); no `get_skills_state` on connect. Keeps the orb, the button, the transcript, the persona picker and history.
- [ ] **D2** (C, MVP, S) One welcome screen, then the system mic prompt: hold, speak, release. A walkie-talkie on purpose: no wake word, no open mic, and why.
- [ ] **D3** (C, MVP, S) Every connection state shown and said: connecting, ready, unreachable, code revoked, daily cap. No Mac paths in errors (a failed boot today tells the user to read `~/Library/Logs/Huxley/huxley.log`).
- [ ] **D4** (C, MVP, S) Keep the screen awake while connected. Auto-lock suspends the web view, drops the socket and cuts a reply or a book mid-sentence. The welcome screen says locking pauses Huxley.
- [ ] **D5** (C, MVP, S) Find out what a timer or reminder does when it fires with the app closed (held until reconnect, or lost), and word the cards to match. Chief offers reminders, so this can't wait.
- [ ] **D6** (C, S) Persona picker: one line each (who, voice, language).
- [ ] **D7** (C, S) "Report a problem": a short note sent as a `client_event` with the turn id, so Mario lands on the exact moment in the log. TestFlight's screenshot feedback also works.
- [ ] **D8** (C, M) Device pass: AirPods (decided: the reply plays in them and the phone's mic records, since the session allows A2DP only, which keeps playback at full quality), an iPhone XS-era phone, cellular.
- [ ] Later: **D9** background audio (books on the lock screen; needs the socket in native code). **D10** push for reminders with the app closed.

### E. Why it's impressive, said by the product itself

- [ ] **E1** (C, MVP, S) "Try this" cards, five moments that show what's hard:
  1. Interrupt it mid-sentence: it stops at once and listens.
  2. Librarian: "set a timer for one minute", then "read me Sherlock Holmes". The timer cuts into the book with a chime, speaks, and the book picks up where it was.
  3. Chief: "what's the weather and the news in San Francisco?" Live tools.
  4. Chief: "search the web for ...". A real-time answer.
  5. Switch Chief -> Buddy -> Librarian: same server, a different voice, personality and set of skills each.
- [ ] **E2** (C, M) "Under the hood" line under each reply: tools called (`search.web_search 820 ms`), release-to-first-sound, what the reply cost ($0.004). For a technical tester the numbers are the wow. Check what `dev_event` already carries before touching the protocol.
- [ ] **E3** (C, S) "How this persona is made": its YAML, read-only. The whole personality is one file.
- [ ] **E4** (C, MVP, S) The story, one screen: built for a blind grandfather who uses it every day on a walkie-talkie with custom ESP32 firmware and a 3D-printed case, run from afar with over-the-air updates; this app talks to the same server through the same protocol; open source (MIT), skills on PyPI. Links to huxley.ma-r-s.com and GitHub. A photo of the walkie, never of him.
- [ ] **E5** (M films, C edits, M) A 60-90 s video: the walkie in a hand, then the phone doing the five moments. For the invite and the landing page.
- [ ] **E6** (C, MVP, S) The invite message Mario sends and the TestFlight "What to test" text.

### F. Privacy, safety, money

- [ ] **F1** (C, MVP, S) `huxley.ma-r-s.com/privacy`: voice goes to OpenAI to be understood and answered; transcripts and logs stay on Mario's server for 30 days; no audio is recorded; nothing sold or shared; deletion on request; contact. TestFlight requires the URL.
- [ ] **F2** (C, MVP, S) Recording off on every tester persona; a nightly job deletes a tester's logs and history 30 days after their last use.
- [ ] **F3** (C, MVP, S) Tester data never enters the repo: it lives outside the checkout, and anything committed uses tester ids, not names.
- [ ] **F4** (C, S) No skill that reaches the outside world (no Telegram, Spotify, messaging): a tester can't make Huxley contact anyone. Buddy keeps `child_safe`.

### G. Seeing what happened

- [ ] **G1** (C, MVP, S) Every gateway decision logged with the tester id: connect, refusal and why, cap reached, frames dropped by type.
- [ ] **G2** (C, S) `huxley-demo list` reads each tester's own logs.
- [ ] **G3** (C, S) An About row with app build and server commit; an app too old for the server says "update from TestFlight" instead of failing.

### H. Before the first tester

- [ ] **H1** (M + C, MVP) Dress rehearsal: Mario and one friend, a TestFlight build, cellular, from the invite message through all five moments. C reads the logs after.
- [ ] **H2** (C, S) Five testers at once on the VM: memory, CPU, release-to-first-sound.
- [ ] **H3** (M, MVP) Send the SF invite.

## Size

MVP: about **6-7 working days** of ours once M1-M4 are answered, plus Apple's first review (1-2 days) and first-time signing friction. The rest: about 3 more.

## Critic pass (fresh agent, cold brief, 2026-12-05)

Changed the plan:

- **On-demand processes -> always-on units.** Cold boots miss the app's 3 s `hello` watchdog, restarts wait on the instance lock, and idle stops kill reminders. The gateway shrank to a static map, the filter and the cap.
- **The cap moved from the runtime to the gateway.** The kill switch fires once per UTC day per persona and only disconnects.
- **The whitelist was too narrow.** It was missing `wake_word` (dead button after any drop), `delete_session`, and the `?persona=` / `?lang=` reconnects. It also lacked size and rate bounds.
- **Timezone goes into every skill's config.** The persona's top-level `timezone` isn't read by the system skill (defaults to Bogotá) or search (UTC).
- **`HUXLEY_PERSONA=chief`**, or the alphabetically first persona boots.
- **iPhone-only build.**
- **Typed code, no deep link.**
- **Librarian gets timers.** No persona had both timers and books, so moment 2 was impossible.
- **Abuelo demo out of the MVP.** It's a rewrite.
- **Search from a datacenter IP tested on day one.**
- **A separate OpenAI org.** Verified in the dashboard the same day: credit and the $30 limit are org-wide.
- **Corrections:** the role a filtered connection would get is `dev`, not `local`; the bundled URL; iOS 17, not 15.

Cut on the critic's advice: the deep link, a runtime change for the cap, our own budget alert (OpenAI emails them), a three-screen onboarding.

## Not in this plan

Android, a web demo, open sign-ups, billing testers, multi-user in the framework, wake word.
