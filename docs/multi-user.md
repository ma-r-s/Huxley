# Letting other people use Huxley (T1.60)

**Status**: `live` (2026-12-05, v3) at https://try.ma-r-s.com on the Pi; Mario is its first tester. v4 (2026-12-09): people sign themselves up from an invite with the name Huxley should call them, can change it in the app, and Mario manages everyone from a People page on his phone ([What Mario does](#what-mario-does)). [What's left](#whats-left) lists the rest before the first invite. v1 was a TestFlight plan; Mario's calls the same day reshaped it: no TestFlight, a web app; the home server behind Cloudflare; testers' OpenAI spend in a project of grandpa's org; a real multi-user shape with painless sign-up, control over who gets in, and a quota per person. v2 (Cloudflare Access sign-in, Huxleys started on demand) was replaced after a critic pass and research on iPhone web apps; [Decisions](#decisions) says why.

## The goal

Mario makes an invite on his phone and sends the message. They tap the link, type what Huxley should call them, and are talking to Huxley a few seconds later: no app store, no password, no code to type. Each person has their own Huxley: their own history, timers, reminders, timezone and allowance. Mario can see who used it, what it cost and what broke, change anyone's allowance, and cut anyone off. Grandpa's walkie never notices.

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
   - the People page: its own listener on the Pi's Tailscale address (:8791),
     answering only Mario's own devices
        |  ws://127.0.0.1:<their port>  + X-Huxley-Connect-Secret
        v
 huxley-person@<id>  one always-on Huxley per person   (systemd user unit)
   ~/huxley-people/<id>/: personas (rendered with their timezone and name), data, logs
   testers memory-capped and last for CPU and disk; household people first (T1.66)
        |  TLS
        v
 OpenAI: the org's one project (Default), the same key and $30 cap as grandpa's server
```

Grandpa's server keeps its port (8765), its token, its tunnel (`walkie.ma-r-s.com`) and its checkout (`~/huxley`). The front runs from its own checkout (`~/huxley-front`), with its own tunnel and hostname; nothing on `try.ma-r-s.com` routes to grandpa.

## What the tester does

1. Gets Mario's message: one line on what Huxley is, and their personal link.
2. Taps it. The page asks **What should Huxley call you?** (prefilled if Mario typed a name), then **Start**: that signs them in, starts their own Huxley (the app says "Waking up your Huxley" for about 12 s the first time) and opens the app. The phone's timezone goes with the form, so their Huxley starts once, in their time. The tap is on purpose: a link preview (iMessage's) or a mail scanner that opens links, even one that runs scripts, never uses the link up, because signing in is a POST only a person's tap sends (the page's script only fills in the timezone and greys the button after a tap). If the phone is already signed in as someone else (Mario trying an invite on his own phone), the page says Start switches it.
3. One welcome screen ("hold the circle, speak, let go"), the mic prompt on the first press, a few "Try this" cards for the persona they're on, an About screen with the story and **their name, which they can change** (their Huxley restarts to learn it, about 15 s; once per 30 s), "Report a problem".
4. Optional: "Add to Home Screen" for a full-screen icon. A browser tab works the same. On iOS 17.2 and later the sign-in carries over to the home-screen copy (cookies are copied at install); measured on the iOS 26.3 simulator against try.ma-r-s.com (2026-12-05): the copy opened signed in, without spending another use of the link. Opening it drops the Safari tab's call (one device at a time per person, the newest wins).

The link works on up to 3 devices for 14 days. The sign-in lasts 180 days from the last use.

## What Mario does

**On his Mac or phone: the People page**, `http://100.75.152.70:8791/` over Tailscale, added to the home screen on the phone (its icon: two people in cream outline on a deep coral, a sibling of the app's ring). It wears the same design as the app and the site (`design.py`). One screen: on a phone a card per person; on a wide screen (760 px and up) a table, one row per person with the numbers in columns and Edit opening under the row, and from 1100 px the invite form and notes in a column beside it:

- everyone, with last seen, today's spend and the total against their allowances, and replies; "invited, not joined yet" for links not used;
- **Make an invite**: a name (optional, only a hint: they type their own), the allowances (defaults filled in). It shows the message once, with Text message and WhatsApp buttons (or press and hold to copy);
- per person: **Rename** (their Huxley restarts to learn it; mid-call it waits for the call to end), **Day $ / All $** (0 up to the monthly cap), **Revoke** (asks first);
- this month's spend for everyone against the cap; the latest "Report a problem" notes.

**Grandpa is one of the people** (T1.66, 2026-12-09): a row like anyone's, with the same Today, In all and Replies, read from his own server's log; his dot says whether that server answers its `/health`; his name opens his day page (huxley-watch's phone app, `[person_pages]` in `front.toml`). His Huxley still runs on its own server (status `elsewhere`), so allowances and revoke are refused for him until it moves under the front; [One kind of person](#one-kind-of-person-t166) is the plan to remove that difference.

**On the Pi** (`huxley-users` is on the PATH after a deploy), the same and the rest:

```
huxley-users add "Alex"                           # an invite (the name is a hint); prints the message
huxley-users add --daily 0.5 --total 2 --until 2027-01-31 --timezone America/Chicago
huxley-users link alex                            # a fresh link (lost phone, expired link)
huxley-users list                                 # who, name, last seen, replies, errors, $ today, $ total
huxley-users set alex --daily 2 --total 10        # change an allowance
huxley-users set alex --name "Alex K"             # rename (re-rendered; applied at their next restart)
huxley-users revoke alex                          # signed out everywhere now, their Huxley stopped
huxley-users restore alex                         # undo, then `link` (never joined: an invite again)
huxley-users wipe alex --yes                      # their directory and record deleted
huxley-users spend                                # this month, per person
huxley-users feedback                             # the latest "Report a problem" notes, with persona and time
```

An invite creates the person as `invited`: a port and allowances, no process. Their Huxley is rendered and started when they join. The id comes from Mario's hint (`alex`, then `alex-2`) or is `guest-<4 hex>`, and never changes on rename: it names their unit and directory. Two people may share a name, so `huxley-users` refuses an ambiguous one and asks for the id. A person's timezone comes from their phone when they join, unless `--timezone` set it first (Mario's wins); after that only `huxley-users set --timezone` changes it (each change would be a fresh "today" for the daily allowance, and a restart).

Huxley knows their name: the front adds "The person you're talking with is called <name>." to each persona's prompt (and each language's override of it) when it renders their files.

## Is it secure

- **Every hop is encrypted or local.** Phone to Cloudflare: TLS (plain `http://` is redirected to `https://` by the front, `308`, and every answer carries HSTS; the zone itself doesn't force https, so Mario's other sites are unchanged). Cloudflare to the Pi: the tunnel, which the Pi dials out; nothing on the Pi listens on the internet. The front to each person's Huxley: loopback. The Pi to OpenAI: TLS.
- **Getting in takes a personal link.** Tokens are 256-bit random; the database keeps only their SHA-256 digests, so a copy of it signs nobody in. A link is spent by a POST from the front's own page; the sign-in is an `HttpOnly`, `Secure`, `SameSite=Lax` cookie the app never sees.
- **Only the app's own page can use a sign-in.** Every POST and the socket must carry the front's `Origin` (or, from a browser that hides it, `Sec-Fetch-Site: same-origin`, which no page can set): no cross-site request forgery, no cross-site socket hijacking. `Referrer-Policy: same-origin` keeps URLs away from other sites; the front's access log is off, so links never reach a log (only an 8-character digest prefix does).
- **Only the front can reach a person's Huxley.** Each listens on 127.0.0.1 and refuses any request without its own connect secret (`HUXLEY_CONNECT_SECRET`, [protocol](./protocol.md#connect-secret)): other processes on the Pi can reach loopback too.
- **A person can only talk.** The front forwards `audio`, `ptt_start`, `ptt_stop`, `wake_word`, `reset`, `ping`, the session-history messages, and `client_event`s under 4 KB whose name is the app's own telemetry (`device`, `mic_*`, `playback_*`, `front.*`, a few more); and only `?persona=` (one of the offered three) and `?lang=`. Installing skills, editing persona files, secrets, restarts, skill events (`system.battery` makes the model speak), the walkie's `device.hello`: dropped and logged.
- **One phone can't flood anything.** Per call: telemetry at 2 a second (30 at once), `reset` (a new model session) one per 5 s, speech up to twice real time, anything else 20 a second; past that, dropped and counted (`rate:<type>` in `front.ws.closed`). A message over 128 KB closes the socket (`1009`); what waits for a starting Huxley is capped at 2 MB.
- **Search can't read the Pi.** The search skill resolves every page's host before fetching it and refuses any non-public address (a name like `127.0.0.1.nip.io` included): the caregiver page and every Huxley listen on this machine.
- **Managing people takes Mario's own device.** The People page listens only on the Pi's Tailscale address, as its own aiohttp app (none of its routes exist on the public listener, and none of the public ones on it). Being on the tailnet isn't enough: devices shared from other accounts are on it, and every process and host-network container on the Pi can reach the address. So it answers only `admin_peers` (the tailnet addresses of Mario's Mac and iPhones; never the Pi's own), only for its own `Host` (DNS rebinding), and takes a form only with its own `Origin` (a site Mario visits can't post to it). No script, a CSP that says so, every name escaped. The monthly cap for everyone is not on it: only `front.toml` changes that, so a lost phone can't raise the ceiling on the shared credit.
- **A name is text someone typed going into a prompt.** It's kept to one line of 40 characters with no control or format characters (`db.clean_name`), on every path: the join page, the app, the People page, the CLI.
- **Revoking is immediate.** `revoke` deletes the person's sign-ins and links; an open call ends within 5 s (close `4401`), and their Huxley is stopped.

## Money (Mario's calls: grandpa's org, then one project and one cap)

**One project, one cap** (Mario, 2026-12-09): everyone's Huxley, grandpa's and the testers', uses the org's Default project and its one key, and the org's **$30/month enforced limit** is the one cap. The front's monthly cap for everyone is set to the same $30 and counts everyone, grandpa included (his spend read from his log), so testers get the front's clean refusal at the moment OpenAI would refuse everyone anyway. Until then the testers had their own project (`huxley-testers`, a $10 limit, service-account key `huxley-front-pi`); its key is out of use since 2026-12-09 and the project waits to be archived (Mario's click: archiving can't be undone). **The credit is the real limit**: on 2026-12-05 the balance was **$19.13 with auto-reload off**, and every walkie and app stops when it reaches $0, whatever the caps say. Grandpa's own use is small ($0.51 so far in December). Guards, strongest first:

1. **The front's caps**, per person per day (their midnight) and in total, and for everyone per month. Spend is each Huxley's `cost.response_done` lines, read by the front every 5 s, plus an estimate for transcribing what people say ($0.006 per minute of speech it forwarded), which those lines don't include. Past a cap, the **next press** is refused with a reason the app shows and the call ends (`4402`). The front also checks every 5 s during a call, so replies nobody pressed for (a reminder firing, a reconnect playing what was queued) end the call too: a call can overrun a cap by at most about 5 s of spend. Default: $1 a day and $5 in all per person, $20 a month for everyone (`front.toml`). **On the Pi the monthly cap for everyone is $30**, the org's limit (it was $8, then $15 on 2026-12-09, then one cap). Grandpa is never refused by the front (it doesn't carry his calls); his spend just leaves testers less room.
2. **The org's limit** in OpenAI (**$30/month, enforced**, emails at $24 and $30): the backstop if the front's accounting is ever wrong (OpenAI's enforcement lags). huxley-watch's OpenAI tile reads the same $30 (`[openai] monthly_limit_usd`).
3. **More credit before more testers.** The credit runs out before the $30 does: buy credit (or turn on auto-reload) before raising anything.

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
| Deploy (from the Mac, clean tree) | `scripts/pi/deploy-front.sh [--force]`: builds the app, waits (up to 10 min) until nobody on the edge ring is using their Huxley (`huxley-users busy --ring edge`; a person file that doesn't read stops it), pushes the commit to the Pi's `front` ref (never `main`), syncs `~/huxley-front`, installs the units, asks again, restarts the front, then each edge Huxley once its person is idle (`render --restart --when-idle`) |
| Testers' memory and CPU, together | `~/.config/systemd/user/huxley-people.slice` (installed by the deploy)                                                                                                                          |
| The front's settings              | `~/.config/huxley-front/front.toml` (example: `server/front/front.example.toml`)                                                                                                                 |
| Testers' OpenAI key               | `~/.config/huxley-front/openai.env` (`HUXLEY_OPENAI_API_KEY=`, mode 600), read only by the person units                                                                                          |
| The tunnel                        | `~/huxley-front/scripts/pi/try-tunnel.sh`, token in `~/.config/huxley-try-tunnel/env`                                                                                                            |
| The People page                   | `admin_bind` (the Pi's Tailscale address), `admin_port` (8791), `admin_peers` (Mario's devices' tailnet addresses), `caregiver_url` in `front.toml`; off unless `admin_bind` is set. Bound in the background, retried every 30 s (`front.admin.bind_failed`): before tailscaled is up after a power cut, the public side runs without it |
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
- **Sign-up behind an invite, not a public request form (v4).** A "request access" form with Mario approving would save him sending a link, but the person waits, and it's the only unauthenticated write surface (bots, pending rows, rate limits, notifications) for people he texts anyway. An invite is a person who hasn't joined yet (no schema change, no race between two taps: the join is one transaction), and the person names themselves.
- **The People page on the tailnet, not an admin role in the public app (v4).** A role in the public app puts the power to invite and raise allowances on the internet behind the same cookie, and every route needs a role check. A separate listener that only Mario's devices reach keeps the public side unchanged. Plain forms and no script: a few people don't need more.
- **Huxley knows their name, so a rename restarts their Huxley (v4).** The name lives in the rendered persona; the runtime needs no change. Their own rename restarts at once (the app says so); Mario's waits for their open call to end, so it never cuts a reply or a book; the same name again restarts nothing (systemd's start limit is 10 in 5 minutes).

## What's left

- [x] **The public URL** (2026-12-05): tunnel `huxley-try` (dashboard-managed) with one route, `try.ma-r-s.com -> http://localhost:8790`, anything else 404; a proxied CNAME `try`; its token in `~/.config/huxley-try-tunnel/env` on the Pi (mode 600, written straight from the API, never displayed); the connector is the container `huxley-try-tunnel`. Made with `cf zero-trust tunnels cloudflared create/configurations update/token get` and `cf dns records create`.
- [x] **The OpenAI key** (2026-12-05): project `huxley-testers` in grandpa's org, its $10 enforced limit, the front's $8 monthly cap; Mario made the key (service account `huxley-front-pi`) and piped it into `~/.config/huxley-front/openai.env` on the Pi (mode 600, never displayed). **2026-12-09, one project**: `openai.env` now holds the Default project's key, copied on the Pi from grandpa's server's `.env` (never displayed; the old file kept as `openai.env.bak-20261209-testers-project`); checked with a call over the public site (a throwaway person, synthesized speech, answered, then wiped).
- [ ] **Archive `huxley-testers`** (Mario, one click in the OpenAI dashboard: Project settings, Archive, type the name): out of use since the switch; this session's safety check stopped Claude from clicking it, since it can't be undone.
- [x] **First real calls over the internet** (2026-12-05, from the Mac through Cloudflare's San Jose edge, synthesized speech, nothing played): "What time is it right now?" answered with the tester's Pacific time; "Set a timer for 10 seconds." set it and the timer spoke up on its own 10 s later, through the proxy; the allowance updated live; the front's count (9 replies, $0.016) matched the Huxley's log. Release to first sound: about 1.05 s on the Pi (model and the Pi's trip to OpenAI included) plus the network. The Pi through Cloudflare's Miami edge: 91 ms round trip on an open socket; from San Jose the best sample was 143 ms. Found and fixed: Chief asked "Do you want me to do that?" before a 10-second timer (its safety rule named reminders; now only messages and what can't be undone).
- [ ] **P2 (Mario, 2 minutes on a real iPhone, on cellular with Wi-Fi off)**: it doubles as the rehearsal (2026-12-09: a separate one with a friend dropped; the tester is technical and has "Report a problem"). What the simulator can't tell: speaker or earpiece, the mic prompt (in Safari, then in the home-screen copy), locking and unlocking mid-use. Done on the simulator already: the invite page, sign-in, the welcome screen, Add to Home Screen (name, icon, opens as a web app) and the sign-in carrying over. To get your link onto the phone: from the phone, ask Claude for it in the chat and tap it; from the Mac, show it as a QR code to scan:
  `ssh mario@100.75.152.70 '~/.local/bin/huxley-users link mario' | grep -o 'https://try.ma-r-s.com/join/[A-Za-z0-9_-]*' | qrencode -t ansiutf8`
- [x] **The Librarian's book** (2026-12-09): LibriVox's _The Adventures of Sherlock Holmes_ read by Ruth Golding (public domain, one narrator, 13.3 h in 12 chapters, one M4B of 386 MB from archive.org item `adventures_sherlock_holmes_rg_librivox`; size and MD5 matched archive.org's) at `~/huxley-library/Arthur Conan Doyle/The Adventures of Sherlock Holmes.m4b` (the catalog takes the title from the file name, the author from the folder), `library = "~/huxley-library"` in `front.toml`. Its cards, run over the public site with synthesized speech: "Read me The Adventures of Sherlock Holmes" streamed it, "Skip ahead two minutes" did, "How much of the book is left?" said 13 h 16 min at 3:33. Found: the Librarian had no timers, so its first card ("Set a timer for one minute", then the book) could never work: timers added. The last card was "What else do you have?" (one book): now "How much of the book is left?".
- [x] **Rehearsal** (2026-12-09, from the Mac over the public site, a throwaway person in America/Los_Angeles, synthesized speech): Chief gave San Francisco's weather in Fahrenheit, Buddy an octopus fact, the Librarian looked up who wrote _Pride and Prejudice_.
- [x] **v4 live** (2026-12-09, deploy a6c4b53): the People page answers Mario's Mac over Tailscale and refuses the Pi itself, another Host, and forms without or with a foreign Origin (403); the public site has no such route. A full sign-up over the public site, synthesized speech: an invite made on the People page (status `invited`, nothing started), the join page with a typed name and a Los Angeles timezone, then "What's my name?" answered "Your name is Sam Rivera." The Librarian's timer card: set without asking, fired 10 s later and spoken. Both throwaway people wiped.
- [ ] **The SF invite**: made 2026-12-09 (`owen`, $1 a day, $5 in all, 14 days, 3 phones); Mario sends the message.

Later: deleting a person's data 30 days after their last use (today: `wipe`, by hand); web push for reminders when the app is closed; a fresh sign-in link from the People page (today: `huxley-users link`).

## One kind of person (T1.66)

Mario, 2026-12-09: "the abstraction of the system (and the main seller of it which is unchangable) is the fact that I can do all the fixes and stuff for any users and the abstraction is great to handle people with different needs without making anyone special." And: "I really want to get to the point where my grandpa is just an implementation of Huxley, like one of the clients using the server, but nothing special in code."

**Done looks like the second walkie**: a second person with a walkie, the phone keeper, Telegram and Spotify, set up only with `huxley-users` and the People page (plus a device build from what `huxley-users device add` prints), with no edit to code, scripts, units or tunnels; and grandpa's setup is exactly what the same commands produce.

- [x] **S1, one list** (2026-12-09, e925e73): grandpa is a row with the status `elsewhere`, his spend and replies read from his own log; one OpenAI project and one $30 cap.

### The shape (plan v3, 2026-12-09)

Mario, after step 3: "I want to press on building the best abstraction and shape for the multi-user stuff. So I can manage and control everything easily and the abstraction works well and is easy to understand." Plan v2's core held; its surface didn't: a person lived in a database row, an optional file, rendered files, a Spotify container with its own life and (for grandpa) a link into another checkout; Mario worked through 16 CLI verbs and 4 per-person shell scripts, while the page he uses could only invite, rename, set allowances and revoke; and `class` changed ten things the file didn't show. An architect designed it cold, then a critic attacked the merge (both 2026-12-09); this is the result.

- **The engine stays one process per person.** The runtime holds one client and one app; its firmware folder, lock and logs are relative to where it runs. A runtime serving several people would be a rewrite for nothing.
- **A person is one id, one folder, one Huxley**, with devices and sidecars attached. Where a fact lives follows who writes it. What Mario sets is in `~/huxley-people/<id>/person.yaml`: `ring`, `protected`, `introduce`, `record`, `keep_logs`, `connect_secret`, `persona_at_boot`, `personas`, `persona`, `spotify`, `page`, `devices`, `env` (more `HUXLEY_` settings, his `HUXLEY_EVENT_NAMES`), `overlay` (lists replace, `null` deletes), and `lan` until his firmware has no LAN fallback. What the person or the system writes stays in the database: name (changed in the app), timezone (set at join), state, port (assigned once), the allowance and the connect secret (decided at step 5: the proxy reads the allowance on every call and the page writes it; the secret has one truth, rendered into `huxley.env`; `set` and `show` hide where they live), and the ledger (sign-in digests, spend, log positions, notes, last seen, change history). Secrets are in `secrets.env` (mode 600) and each persona's `data/secrets/`; what they made is in `personas/*/data/`, `logs/`, `firmware/`. Everything else (env, rendered personas, unit drop-in, Soloist unit, their line in the door's table) is rendered and never edited. Mario sees a person through `show` and the person page, never through where a field is stored.
- **No classes.** Presets (`guest`, `household`) only fill in a new file; nothing reads them afterwards, so the file says everything a person gets. `ring` is only which code runs them (`edge`: `~/huxley-front`, deployed with the front; `stable`: `~/huxley`). `protected: true` means a change or restart waits for Mario's yes, and the first claim on memory, CPU and disk. `introduce: true` means the front adds their name line, news place, the shared library and the skills' timezones to a persona written for anyone; without it a persona is passed through as written (abuelos, written for one person). It is a person setting, not a persona one: the persona schema stays the framework's, and the twin on abuelos must not get his facts. `record` overrides the persona's own `recording:`. Everyone's persona starts at boot (today a tester's reminders wait until they open the app after any restart), and everyone restarts forever with backoff (no start limit to reset).
- **One vocabulary, person first.** `huxley-users` on the Pi; `scripts/pi/people` runs it from the Mac over `ssh -t` (`deploy` and `firmware push` run on the Mac). The page offers the same verbs. Terminal only, on purpose: anything needing a code, a typed password, a file, or that can't be undone.

  | Need | Verb | On the page |
  |---|---|---|
  | Invite | `add [--preset]`, `link` | Invite |
  | Who, spend, notes | `list`, `spend`, `feedback` | home |
  | One person, all of it | `show [--json]`: settings, health, busy, unit, devices, running commit, drift (render or commit not what the file says), pending changes, recent changes | person page |
  | Change a setting | `set k=v`, `edit`: prints the plan (what renders differently, whether it restarts), applies, records old and new, prints the command that undoes it; protected: held until `--yes` | form, with plan and confirm |
  | Restart | `restart [--now]` (waits until idle) | button |
  | Stop, start, delete | `revoke`, `restore`, `wipe` | revoke, restore |
  | Logs | `logs [-f]` | latest errors |
  | Devices | `device add KIND [--token -]` (new tokens, or import a device's own), `device remove` | list, last seen |
  | Walkie update | `firmware push DIR`, `offer V`, `withdraw`, `status` | status, offer |
  | Wi-Fi | `wifi add\|forget\|list` (password on stdin) | list |
  | Console | `console LINE` | |
  | Telegram | `telegram login +N` | |
  | Spotify | `spotify pair\|restart\|status` (pairing needs the LAN: terminal) | status |
  | Deploy | `deploy edge\|stable` | running commit per person |

  `render`, `where`, `busy`, `health`, `admin` and `parity` leave the vocabulary (internals, `show --json`, the plan); `admin.sh`, `wifi.sh`, `telegram-login.sh` and `soloist.sh` become verbs; `deploy-front.sh` and `deploy-remote.sh` become `deploy`.
- **One management code.** The front on the edge ring renders everyone, each with their own ring's personas and runtime. A stable copy of the front never manages anyone (it would read settings it doesn't know and stop deploys). For a protected person a change waits for a yes (`set --yes`); a render that differs from what runs becomes a pending change, shown with its diff (today's parity), once the front runs someone protected (step 7: until then it would hold nobody).
- **Sidecars.** `spotify: on` gives `huxley-soloist@<id>.service`: the container `huxley-soloist-<id>` in the foreground (`--rm`, removed before start, stopped by the unit, restarted forever by systemd, not by Docker), ports derived from the person's port and checked against what already listens on the box, data in their persona's `data/soloist`; enabled and stopped with them, removed by wipe. His container keeps its name and ports until a quiet window.
- **Devices.** `device add ID walkie` writes the device and admin tokens to `secrets.env`, makes `firmware/` and prints what the build needs once; `--token -` imports a device's own token instead (his walkie's is in its NVS, the keeper's is compiled into the APK on his phone: new ones would strand them). `keeper` writes the event token and its event names. No `rotate` from afar: it strands the device.
- **Allowances are for app calls.** Only the front's proxy can hold someone to one; a walkie, the keeper, Telegram and reminders never pass it. A person with devices has `allowance: none`, and the monthly cap at OpenAI counts everyone.
- **One device door.** `huxley-door`, a small process of its own, apart from the front, so a front deploy never cuts his book. It reads the request head, finds the person by the SHA-256 of the bearer token, adds that person's connect secret, and copies bytes both ways untouched (audio, firmware updates, `/events`, reconnects). It keeps Cloudflare's client headers, so no device is ever taken for a local caller; it answers only `/`, `/firmware/` and `/events/`; an unknown token gets a 401 at the door, never reaching a Huxley. Its table is rendered from active people (digests only); revoke and wipe drop them; each Huxley still checks the real token; the admin token never crosses it. It takes over `walkie.ma-r-s.com`, so his walkie keeps its address and token. It runs from the edge ring during the twin's trial and moves to stable, with an OK'd deploy, before his walkie uses it. Rejected: a hostname per person (the tunnel's API replaces the whole route list, so one bug takes him offline, and it needs a zone-wide Cloudflare credential on the Pi); devices straight to each Huxley (fails the second-walkie test).
- **Not doing**: moving his facts out of `abuelos/persona.yaml` (1,238 lines in three languages, tuned against real failures; a persona fitted to one person is fine, the renderer just stops changing it); stock firmware images; the `tell me` allowance (later); a Huxley taking two clients at once; renaming states (`revoke` deletes sign-ins, it isn't a pause); `device rotate`; a `watch:` block before huxley-watch reads people; the file as the only truth (the split by who writes it is the rule).

### What would break him if he moved today

A critic read the template against his setup (2026-12-09). Each of these goes into the parity test:

- The template unit waits up to 2 minutes for port 8765's `/health`, his own port, on every start; stops for good after 10 failures in 5 minutes (only the front's proxy restarts it, and walkie traffic never passes the front); and gives him tester priorities (killed first, 400 MB, idle disk).
- The renderer would change his news place (it takes it from the timezone), add an English name line his prompt forbids, drop recording, leave out `sounds/` (the spoken clip for when OpenAI is down, an audio surface) and `books/shelf.json`, delete personas the front doesn't offer, and write an env without his Telegram, device, admin and event settings or `HUXLEY_PERSONA_AT_BOOT`, keeping 30 days of logs.
- The connect secret also guards `/health`, which huxley-watch, the People page's dot, `admin.sh` and the deploy's idle check call without it: the watch would alarm all night.
- Spotify's Soloist is one container on fixed ports with its data path defaulting to his persona: a second Spotify person can't exist, and moving his data breaks his.
- `adopt` linked his logs into the old checkout; his firmware images live in the old checkout's `firmware/`.
- Backups are one startup snapshot on the same disk: an off-box copy comes before any data move.

### Order

1. **Person file, classes, render fixes** (done 2026-12-09, 8c0564e and b823718). `person.yaml` (`server/front/src/huxley_front/person_file.py`): `class` (`tester`, the default, today's rules byte for byte; `household`, the persona as written), `personas`, `persona`, `persona_at_boot`, `log_keep_days`, `connect_secret`, `lan` (listen on every address), `env` (more `HUXLEY_` settings) and `overlay`; secrets in `secrets.env`. A household person's unit gets a drop-in (never gives up, first in line); the template no longer waits for 8765. **Parity on the Pi**: his draft (`~/huxley-people/grandpa/person.yaml`, nine lines, nothing secret) renders his persona, `sounds/`, `books/` and all twelve env settings exactly as he runs them:

   ```
   huxley-users parity grandpa --persona-dir ~/huxley/server/personas --env ~/huxley/server/runtime/.env \
     --also-env ~/.config/huxley-front/openai.env --also-env <(grep -E '^(HUXLEY_ADMIN_TOKEN|...)=' ~/huxley/server/runtime/.env) \
     --assume HUXLEY_SERVER_PORT=8765 --assume HUXLEY_LOG_FILE=logs/huxley.log --assume TZ=$(timedatectl show -p Timezone --value)
   grandpa: the render matches what they run
   ```

   Since step 2 it covers the unit too (`--unit ~/.config/systemd/user/huxley.service --assume OOMScoreAdjust=200 --assume UMask=0002`, the two his unit inherits from the user manager): three differences, each on purpose: `ExecStart` (the same command, pointed at `~/huxley`), `WorkingDirectory` (his own directory) and `StartLimit` (never gives up; his 5 in 10 s is never reached at 3 s between restarts).
2. **Rings and restart-when-idle** (done 2026-12-09, 9f8de7f). `ring` in the person file: `edge` (`~/huxley-front`, deployed with the front; a tester's default) or `stable` (`~/huxley`; a household person's default: their drop-in runs `uv run --project ~/huxley --package huxley huxley`, output to the journal). Renders read the ring's personas. `huxley-users busy [ID] [--ring R]` asks the three questions grandpa's deploy asks (pressed or spoke in the last 3 minutes, a stream playing, something waiting to be heard on `/health`, asked with the person's connect secret) for anyone: exit 3 while someone is busy, 4 when a person file doesn't read; a Huxley that isn't running is idle. `deploy-front.sh` waits for the edge ring, asks again before restarting the front, and restarts each edge Huxley only once its person is idle. A person on the stable ring names their `personas` and `persona` (the front's offer is the edge ring's). `deploy-remote.sh` keeps its own wait for grandpa until the cutover, where it becomes `huxley-users busy --ring stable`; after his restart it re-renders anyone else on the stable ring and restarts them once idle (nobody yet). A critic read it (taken: one bad person file no longer turns the wait off or stops a deploy halfway; the restarts wait per person; parity reads template drop-ins and `Environment=` by name).
3. **Probes learn the connect secret; ops scripts take a person; one Soloist per person** (done 2026-12-09). `huxley-users where ID` prints, with no secrets, where anyone's Huxley is: directory, checkout and its Python, env files, persona and data folder, logs, firmware folder, unit, Soloist container and ports. For a person the front runs that's their directory and ring; for someone whose Huxley runs elsewhere it's worked out from the server directory their logs link points into (its `.env`, the checkout around it, the unit systemd runs there), so grandpa's answer today is exactly his `~/huxley/server/runtime`, `huxley.service` and `abuelos/data`. `huxley-users admin ID ROUTE` and `huxley-users health ID` send the admin token and the connect secret only in headers, both read from the person's env files the way their Huxley reads them; `admin.sh`, `wifi.sh` and `telegram-login.sh` take the person first. The People page and the busy check ask every running person's `/health` with the secret their Huxley asks for. A person's Soloist is what the personas they run give the Spotify skill: a person file's `spotify: {ws, pcm}` renders their own ports and container (`scripts/pi/soloist.sh ID`); without it, the skill's defaults, which only one person can have (`where --soloist` refuses a clash). huxley-watch's probes are the monitoring session's (T1.42).
4. **One vocabulary** (done 2026-12-09, 7797db7, fdd82d4, 5124acf; `device add` moved to step 7, where the first device joins someone: `show [--json]`, `restart` when idle, `logs [-f]` on their clock, `console`, `firmware status|offer|withdraw|receive` (`push` from the Mac), `wifi`, `spotify status|restart`, `telegram login` and `deploy edge|stable` from the Mac, all through `scripts/pi/people`; `wifi.sh`, `soloist.sh` and `admin.sh` are old names for them; `set key=value` and `edit` with the plan, the undo, `--yes` for someone `protected`, and `history`, the page's and the app's changes recorded too; a critic's nine findings fixed: `logs -f` reads a new run from its start, nothing restarts grandpa's Soloist, a secret typed at a terminal isn't echoed, a person file refuses secret-looking `env` names, a firmware build never silently replaces another of the same name). The verbs above on `huxley-users` (`show`, `set` with plan, history and undo, `restart` when idle, `logs`, `firmware`, `wifi`, `console`, `telegram login`, `spotify restart|status`), the four per-person scripts folded in, `scripts/pi/people` from the Mac. Grandpa: read-only verbs and the admin ones work through today's `elsewhere` plumbing; nothing of his changes.
5. **Settings, not classes** (done 2026-12-09). `class` is gone: every difference is its own setting, and no file is a guest, every setting at its default. `ring` (`edge`), `protected` (false: a change waits for `--yes`; the unit never gives up restarting, 3 s apart with no backoff, and comes first for memory, CPU and disk), `introduce` (true: their name in the prompt, a news place and the skills' timezones from their timezone, the shared library; false: the persona as written, timezone only), `record` (false: the persona's `recording:` removed), `keep_logs` (30 days; 0 keeps every log and sends the console to the journal), `connect_secret` (true), `persona_at_boot` (false), `page` (the link on their name, from `front.toml`'s `person_pages`). Presets only fill a new file: `household` is `ring: stable`, `protected`, not introduced, recorded, every log, no connect secret, persona at boot. The unit template stays a guest's whole unit (UMask 0002 and 30 s to stop now for everyone) and the drop-in adds only what a setting changes. A critic changed the plan before any code: persona at boot stays off for guests (their reminders already wait for their next connect, and an absent guest's fired timer would hold every deploy for 10 minutes), guests keep stopping after 10 failures in 5 minutes (their next call starts them again), protected gets no backoff (systemd 255's `RestartSteps` never resets while the unit runs), the template is not a stub (a deploy installs it minutes before the drop-ins exist), held renders wait for step 7, and an `elsewhere` person's draft that doesn't read never stops a deploy. Migration in two phases so no deploy meets a file it can't read: `class` and `log_keep_days` are still read (`class: household` as that preset, under what the file says itself) and `show` asks for them to go; grandpa's draft rewritten with `set grandpa class=null ...` (the plan shows nothing renders differently), parity rerun. **5b**, later: the old keys and `person_pages` removed.
6. **The page as the control panel**: a person page with `show`, restart, revoke and restore, a settings form with the plan and a confirm, firmware status and offer, the Wi-Fi list, latest errors, Spotify status, recent changes.
7. **Devices and the door on the twin**: the twin board as a new edge person built only with `huxley-users` (`add --preset household`, `device add`), the door running from edge, for a week. Then **7b, Soloist units** for the twin (waits on a Spotify account for it).
8. **huxley-watch learns people** from `show --json` (T1.42's session): before he has a connect secret, its probe must send it.
9. **His walkie through the door**: the door moves to stable with an OK'd deploy; the firmware's self-reverting `server <uri> <min>`, then the tunnel's route (rollback: move it back). His server unchanged; he keeps `lan` while his firmware has a LAN fallback.
10. **Cutover**, with Mario's OK in a quiet window, after a standing off-box backup exists for everyone: his file is what `add --preset household` and `device add --token -` produce plus his pins (port 8765, his Soloist); his data, logs and firmware move; `huxley.service` disabled, not just stopped (two Huxleys would fight over Telegram and fire reminders twice); the old directory read-only for two weeks.
11. **Delete the scaffolding**: `elsewhere`, `adopt`, `where`'s elsewhere branch, parity's migration use, the secret toggle, `huxley.service`, `huxley-user.service`, `install.sh`, `deploy.sh`, `deploy-remote.sh`.

## Not in this plan

Open public sign-up, billing people, multi-user inside the runtime, Android-specific work (it should just work), wake word.
