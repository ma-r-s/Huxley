# Letting other people use Huxley (T1.60)

**Status**: `live` (2026-12-05, v3) at https://try.ma-r-s.com on the Pi; Mario is its first tester. [What's left](#whats-left) lists the rest before the first invite. v1 was a TestFlight plan; Mario's calls the same day reshaped it: no TestFlight, a web app; the home server behind Cloudflare; testers' OpenAI spend in a project of grandpa's org; a real multi-user shape with painless sign-up, control over who gets in, and a quota per person. v2 (Cloudflare Access sign-in, Huxleys started on demand) was replaced after a critic pass and research on iPhone web apps; [Decisions](#decisions) says why.

## The goal

Mario runs one command with someone's name and gets a message to send them. They tap the link on their phone and are talking to Huxley a few seconds later: no app store, no password, no code to type. Each person has their own Huxley: their own history, timers, reminders, timezone and allowance. Mario can see who used it, what it cost and what broke, change anyone's allowance, and cut anyone off. Grandpa's walkie never notices.

## The rule that doesn't change

Huxley is one person talking to one agent (`vision.md`). Every guarantee the runtime makes (focus, interruption, eviction, history, reminders) assumes it, and rewriting the runtime to hold many people at once would take weeks and weaken all of them.

So **many people means many agents**: each person gets their own Huxley process with its own data, behind one front door that knows who is who. The runtime gained one setting (a connect secret) and nothing else. The multi-user part is a new ops package, `server/front/` (huxley-front), the way `huxley-watch` sits beside the server.

## The shape

```
 phone browser (Safari / Chrome), optionally added to the home screen
        |  https + wss  try.ma-r-s.com
        v
 Cloudflare (TLS) --- tunnel "huxley-try" (the Pi dials out; no open port)
        v
 huxley-front  127.0.0.1:8790 on the Pi            (server/front, aiohttp)
   - invite links -> a sign-in cookie (HttpOnly, 180 days, pushed out by use)
   - serves the app (clients/pwa/dist), same origin as the socket
   - /ws: forwards only what a person needs to talk; allowances; revocation
   - reads each person's spend from their Huxley's log
        |  ws://127.0.0.1:<their port>  + X-Huxley-Connect-Secret
        v
 huxley-person@<id>  one always-on Huxley per person   (systemd user unit)
   ~/huxley-people/<id>/: personas (rendered with their timezone), data, logs
   memory-capped, behind grandpa's server for CPU and disk, after it at boot
        |  TLS
        v
 OpenAI project "huxley-testers" (grandpa's org): its own key and budget
```

Grandpa's server keeps its port (8765), its token, its tunnel (`walkie.ma-r-s.com`) and its checkout (`~/huxley`). The front runs from its own checkout (`~/huxley-front`), with its own tunnel and hostname; nothing on `try.ma-r-s.com` routes to grandpa.

## What the tester does

1. Gets Mario's message: one line on what Huxley is, and their personal link.
2. Taps it, then **Start** on the page it opens: that signs them in and opens the app. The tap is on purpose: a link preview (iMessage's) or a mail scanner that opens links, even one that runs scripts, never uses the link up, because signing in is a POST only a person's tap sends.
3. One welcome screen ("hold the circle, speak, let go"), the mic prompt on the first press, a few "Try this" cards for the persona they're on, an About screen with the story, "Report a problem".
4. Optional: "Add to Home Screen" for a full-screen icon. A browser tab works the same. On iOS 17.2 and later the sign-in carries over to the home-screen copy (cookies are copied at install); measured on the iOS 26.3 simulator against try.ma-r-s.com (2026-12-05): the copy opened signed in, without spending another use of the link. Opening it drops the Safari tab's call (one device at a time per person, the newest wins).

The link works on up to 3 devices for 14 days. The sign-in lasts 180 days from the last use.

## What Mario does

On the Pi (`huxley-users` is on the PATH after a deploy):

```
huxley-users add "Alex Kim"                       # prints the message to send, link included
huxley-users add "Sam" --daily 0.5 --total 2 --until 2027-01-31 --timezone America/Chicago
huxley-users link alex-kim                        # a fresh link (lost phone, expired link)
huxley-users list                                 # who, last seen, replies, errors, $ today, $ total
huxley-users set alex-kim --daily 2 --total 10    # change an allowance
huxley-users revoke alex-kim                      # signed out everywhere now, their Huxley stopped
huxley-users restore alex-kim                     # undo, then `link`
huxley-users wipe alex-kim --yes                  # their directory and record deleted
huxley-users spend                                # this month, per person
huxley-users feedback                             # the latest "Report a problem" notes, with persona and time
```

`add` creates the person, renders their directory, starts their Huxley and prints the message. A person's timezone comes from their phone at the first visit, once, unless `--timezone` sets it; after that only `huxley-users set --timezone` changes it (each change would be a fresh "today" for the daily allowance, and a restart).

## Is it secure

- **Every hop is encrypted or local.** Phone to Cloudflare: TLS (plain `http://` is redirected to `https://` by the front, `308`, and every answer carries HSTS; the zone itself doesn't force https, so Mario's other sites are unchanged). Cloudflare to the Pi: the tunnel, which the Pi dials out; nothing on the Pi listens on the internet. The front to each person's Huxley: loopback. The Pi to OpenAI: TLS.
- **Getting in takes a personal link.** Tokens are 256-bit random; the database keeps only their SHA-256 digests, so a copy of it signs nobody in. A link is spent by a POST from the front's own page; the sign-in is an `HttpOnly`, `Secure`, `SameSite=Lax` cookie the app never sees.
- **Only the app's own page can use a sign-in.** Every POST and the socket must carry the front's `Origin` (or, from a browser that hides it, `Sec-Fetch-Site: same-origin`, which no page can set): no cross-site request forgery, no cross-site socket hijacking. `Referrer-Policy: same-origin` keeps URLs away from other sites; the front's access log is off, so links never reach a log (only an 8-character digest prefix does).
- **Only the front can reach a person's Huxley.** Each listens on 127.0.0.1 and refuses any request without its own connect secret (`HUXLEY_CONNECT_SECRET`, [protocol](./protocol.md#connect-secret)): other processes on the Pi can reach loopback too.
- **A person can only talk.** The front forwards `audio`, `ptt_start`, `ptt_stop`, `wake_word`, `reset`, `ping`, the session-history messages, and `client_event`s under 4 KB whose name is the app's own telemetry (`device`, `mic_*`, `playback_*`, `front.*`, a few more); and only `?persona=` (one of the offered three) and `?lang=`. Installing skills, editing persona files, secrets, restarts, skill events (`system.battery` makes the model speak), the walkie's `device.hello`: dropped and logged.
- **One phone can't flood anything.** Per call: telemetry at 2 a second (30 at once), `reset` (a new model session) one per 5 s, speech up to twice real time, anything else 20 a second; past that, dropped and counted (`rate:<type>` in `front.ws.closed`). A message over 128 KB closes the socket (`1009`); what waits for a starting Huxley is capped at 2 MB.
- **Search can't read the Pi.** The search skill resolves every page's host before fetching it and refuses any non-public address (a name like `127.0.0.1.nip.io` included): the caregiver page and every Huxley listen on this machine.
- **Revoking is immediate.** `revoke` deletes the person's sign-ins and links; an open call ends within 5 s (close `4401`), and their Huxley is stopped.

## Money (Mario's call: a project in grandpa's org)

Grandpa's org has a **$30/month enforced limit** and the only credit, and **the credit is shared**: on 2026-12-05 the balance was **$19.13 with auto-reload off**, and grandpa's walkie stops when it reaches $0, whatever the monthly limits say. Grandpa's own use is small ($0.01 in the first five days of December). So the testers' caps are kept under the balance, not just under the org limit. Three guards, strongest first:

1. **The front's caps**, per person per day (their midnight) and in total, and for everyone per month. Spend is each Huxley's `cost.response_done` lines, read by the front every 5 s, plus an estimate for transcribing what people say ($0.006 per minute of speech it forwarded), which those lines don't include. Past a cap, the **next press** is refused with a reason the app shows and the call ends (`4402`). The front also checks every 5 s during a call, so replies nobody pressed for (a reminder firing, a reconnect playing what was queued) end the call too: a call can overrun a cap by at most about 5 s of spend. Default: $1 a day and $5 in all per person, $20 a month for everyone (`front.toml`). **On the Pi the monthly cap for everyone is $8** until more credit is bought, so grandpa keeps at least $11 of the balance.
2. **The project's hard limit** in OpenAI (`huxley-testers`, **$10/month, enforced**, an email at $10), a little above the front's monthly cap: the backstop if the front's accounting is ever wrong (OpenAI's enforcement lags). Grandpa keeps at least $9 of today's balance even if both fail.
3. **More credit before more testers.** Raising the testers' caps means buying credit (or turning on auto-reload) first; the org limit ($30) only matters after that.

What the caps don't see: the conversation summary a Huxley writes when a session ends (one small text call). Measured: **$0.0053 per reply** on average (204 production replies); a 15-minute try is about 30 replies, about **$0.16**. The local end-to-end run on 2026-12-05 counted $0.0055 for two questions: the Huxley's own $0.0051 (three replies) plus $0.0004 of transcription estimate for 4.1 s of speech.

## Sharing the Pi with grandpa

| Risk                      | Measured                               | Guard                                                                                                |
| ------------------------- | -------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Memory                    | 11.5 GB free of 16; ~120 MB per Huxley; grandpa's peaks ~230 MB | `MemoryMax=400M` per person, all of them in `huxley-people.slice` (`MemoryHigh=3G`, `MemoryMax=4G`), `OOMScoreAdjust=500` (they die first) |
| CPU                       | 8 cores, load ~0.3                     | The slice's `CPUWeight=20` (grandpa's is 100), `Nice=10`                                             |
| Disk                      | 101 GB free of 229                     | `IOSchedulingClass=idle`; telemetry rate-limited per call; a broken Huxley stops after 10 restarts in 5 min (the person's next call tries again) |
| Boot                      |                                        | Each person's Huxley waits for NTP and for grandpa's `/health` (up to 2 min)                         |
| Power cuts                | 4 unplanned reboots in 3 days (T1.59)  | None: everything comes back by itself; testers see "Waking up your Huxley" meanwhile                 |
| A tester reaching grandpa |                                        | Separate hostname, tunnel, checkout, ports, data root; the front's filter; grandpa's token unchanged |

## On an iPhone, a web app is not a native app

Measured in T1.27 (October, iOS 18.6): the mic prompt comes back on each visit of a home-screen web app; an open mic routes replies to the earpiece; a recording indicator stays on; locking the screen stops it. What the app does about each:

- **The mic prompt**: the welcome screen tells Safari users to set the site's Microphone to Allow (a Safari tab remembers it; a home-screen copy may still ask).
- **The earpiece**: in an iOS browser the mic is opened with `echoCancellation: true`, reported to route playback to the loudspeaker on recent iOS (logged per page as `client.front.mic_constraints`). Unverified on a phone: P2 below.
- **The screen**: a Screen Wake Lock while connected (Safari 16.4+, home-screen apps 18.4+).
- **Coming back from the background**: a WebKit bug can leave a new socket stuck connecting; the app reloads itself if so (logged as `client.front.page_reload`, `reason` `stuck_connecting`). A screen that stopped the app (out of time, signed out) reloads when the app comes back to the front, and has a "Check again" button.

Android Chrome and desktop browsers have none of these. The native app (a $99 Apple account) would load the same hosted app with the same front.

## Running it

| What                              | Where                                                                                                                                                                                            |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Deploy (from the Mac, clean tree) | `scripts/pi/deploy-front.sh`: builds the app, pushes the commit to the Pi's `front` ref (never `main`), syncs `~/huxley-front`, installs the units, restarts the front and every person's Huxley |
| Testers' memory and CPU, together | `~/.config/systemd/user/huxley-people.slice` (installed by the deploy)                                                                                                                          |
| The front's settings              | `~/.config/huxley-front/front.toml` (example: `server/front/front.example.toml`)                                                                                                                 |
| Testers' OpenAI key               | `~/.config/huxley-front/openai.env` (`HUXLEY_OPENAI_API_KEY=`, mode 600), read only by the person units                                                                                          |
| The tunnel                        | `~/huxley-front/scripts/pi/try-tunnel.sh`, token in `~/.config/huxley-try-tunnel/env`                                                                                                            |
| People's directories              | `~/huxley-people/<id>/` (personas, data, `logs/huxley.log`, `huxley.env`)                                                                                                                        |
| The database                      | `~/.local/share/huxley-front/front.db` (people, link and sign-in digests, spend, notes)                                                                                                          |
| The front's log                   | `journalctl --user -u huxley-front -o cat` (JSON lines; events in [observability](./observability.md#the-front-door-huxley-front))                                                               |
| A person's log                    | `~/huxley-people/<id>/logs/huxley.log`                                                                                                                                                           |

## Decisions

- **Invite links, not Cloudflare Access (v2).** Access's email-code sign-in is a redirect flow that home-screen web apps on iOS handle badly (the sign-in can land in Safari, not the app), it needs the tester to type a code, and adding people means Cloudflare API calls. A link is a tap and a Start button, works the same in a tab and a home-screen app, and the allowlist is simply who has a link.
- **Always-on Huxleys, not started on demand (v2).** A cold start is ~12 s (measured) against the app's 3 s hello watchdog, and a stopped Huxley can't fire a tester's reminder. At ~120 MB each, a handful of always-on processes is cheap on this Pi.
- **The front's own caps, not the runtime's kill switch.** The runtime's per-day kill switch is per process and per persona and ends a session mid-reply; the front's caps are per person and across all, and refuse at the next press.
- **A second tunnel and a second checkout.** Testers' deploys and restarts never touch grandpa's checkout, units or tunnel.
- **A connect secret in the runtime.** Loopback isn't private on a shared box; the secret is one optional setting, off unless set.

## What's left

- [x] **The public URL** (2026-12-05): tunnel `huxley-try` (dashboard-managed) with one route, `try.ma-r-s.com -> http://localhost:8790`, anything else 404; a proxied CNAME `try`; its token in `~/.config/huxley-try-tunnel/env` on the Pi (mode 600, written straight from the API, never displayed); the connector is the container `huxley-try-tunnel`. Made with `cf zero-trust tunnels cloudflared create/configurations update/token get` and `cf dns records create`.
- [x] **The OpenAI key** (2026-12-05): project `huxley-testers` in grandpa's org, its $10 enforced limit, the front's $8 monthly cap; Mario made the key (service account `huxley-front-pi`) and piped it into `~/.config/huxley-front/openai.env` on the Pi (mode 600, never displayed).
- [x] **First real calls over the internet** (2026-12-05, from the Mac through Cloudflare's San Jose edge, synthesized speech, nothing played): "What time is it right now?" answered with the tester's Pacific time; "Set a timer for 10 seconds." set it and the timer spoke up on its own 10 s later, through the proxy; the allowance updated live; the front's count (9 replies, $0.016) matched the Huxley's log. Release to first sound: about 1.05 s on the Pi (model and the Pi's trip to OpenAI included) plus the network. The Pi through Cloudflare's Miami edge: 91 ms round trip on an open socket; from San Jose the best sample was 143 ms. Found and fixed: Chief asked "Do you want me to do that?" before a 10-second timer (its safety rule named reminders; now only messages and what can't be undone).
- [ ] **P2 (Mario, 2 minutes on a real iPhone, on cellular with Wi-Fi off)**: it doubles as the rehearsal (2026-12-09: a separate one with a friend dropped; the tester is technical and has "Report a problem"). What the simulator can't tell: speaker or earpiece, the mic prompt (in Safari, then in the home-screen copy), locking and unlocking mid-use. Done on the simulator already: the invite page, sign-in, the welcome screen, Add to Home Screen (name, icon, opens as a web app) and the sign-in carrying over. To get your link onto the phone: from the phone, ask Claude for it in the chat and tap it; from the Mac, show it as a QR code to scan:
  `ssh mario@100.75.152.70 '~/.local/bin/huxley-users link mario' | grep -o 'https://try.ma-r-s.com/join/[A-Za-z0-9_-]*' | qrencode -t ansiutf8`
- [ ] **The Librarian's books**: LibriVox's _The Adventures of Sherlock Holmes_ read by Ruth Golding (public domain, one narrator, 13.5 h, one M4B of 386 MB: archive.org item `adventures_sherlock_holmes_rg_librivox`, file `TheAdventuresOfSherlockHolmes_librivox.m4b`) as `~/huxley-library/Arthur Conan Doyle/The Adventures of Sherlock Holmes.m4b` on the Pi (the catalog takes the title from the file name and the author from the folder), then `library = "~/huxley-library"` in `front.toml` and the people's Huxleys restarted. Waiting on Mario's OK to download. Until then the Librarian's shelf is empty, though the picker says it can read a book.
- [ ] **The SF invite**: `huxley-users add "<their name>"` (default allowances: $1 a day, $5 in all; the phone sets the timezone), and Mario sends the message it prints.

Later: deleting a person's data 30 days after their last use (today: `wipe`, by hand); web push for reminders when the app is closed; Mario's phone and grandpa's walkie as people of their own behind the front.

## Not in this plan

Open public sign-up, billing people, multi-user inside the runtime, Android-specific work (it should just work), wake word.
