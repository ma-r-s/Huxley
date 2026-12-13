# Huxley at home: a Raspberry Pi and a phone (T1.69)

**Status: plan, 2026-12-13. Only step 1 has started; there is no installer yet.** Today's way in is the [README](../README.md) quick start: a browser on the same computer.

Mario, 2026-12-13: "we do need a way for like people to just have a Raspberry and a phone and to be able to install it and add a phone easily. ... Not for my grandpa because my grandpa won't need anything and I'm managing everything for him. But for a regular person to be able to do these things." And: "I want the abstraction to have like a default, like, hey, here's an app we made so you can use it, an Apple Watch app, and the device I published online, open source. But of course, I expect people to build their own things."

## Done looks like

Someone who has never seen the repo, with a Raspberry Pi 4 or 5 (64-bit Raspberry Pi OS), a phone and an OpenAI key:

1. runs one command on the Pi and answers a few questions;
2. scans a QR code with the phone, types a name, talks;
3. adds another phone with another QR code;
4. updates with one command.

No file edited by hand, and nothing that names Mario or his servers.

## The shape

- **No separate single-user mode.** The install is [huxley-front](./multi-user.md) with one person in it: the same people, person files and links Mario uses. A household is more rows.
- **Three default clients, one contract.** The web app (the default: nothing to install), the Apple Watch app, the walkie (firmware and printed case). Anyone's own device speaks the same [protocol](./protocol.md).
- **Monitoring isn't part of Huxley.** huxley-watch is Mario's own and moves to a private repo. Huxley keeps what it offers everyone: structured logs, `/health`, `huxley-users show --json`.
- **The address is Tailscale Funnel.** Browsers give a page the microphone only over https. Funnel is free, gives the Pi an https name, works away from home and needs nothing on the phone. Against: it's in beta with unstated bandwidth limits, and the owner needs a Tailscale account and one approval in a browser. Rejected as the default: Tailscale Serve (the app on every phone), a Cloudflare tunnel (needs a domain; it's what Mario runs, and it keeps working), a local certificate (trusted by hand on each phone).
- **Managing people is terminal only at first.** The People page can change any setting and stays off the public address. A Funnel owner already has a tailnet, so later it opens there, as it does for Mario.

## Order

1. **Anyone's, not Mario's.**
   - [x] The front's defaults, pages and refusals, and the app's words, name nobody (`test_nobodys_name.py`).
   - [x] The shared persona rules in the persona's language (Mario's OK, 2026-12-13): the Spanish text as it was, except the one example that offered to tell Mario; an English set for every other language. Checked by composing every persona before and after: the production Spanish prompt is today's with that one phrase replaced; the English and French ones carried Spanish rules and now carry English. It reaches his server only with a deploy Mario approves.
   - [ ] No lifetime allowance for the owner. `total_usd` defaults to $5 for good, so today an owner would be told to ask themselves for more. Daily and monthly caps stay, asked at install.
   - [ ] Weather outside the 18 listed timezones falls back to New York; ask for the place instead.
   - [ ] The watch app's server address is a build setting with no default.
2. **By hand on a real Pi.** A small package (`huxley-home`: the runtime, the front and Chief's skills, no Telegram, whose `tgcrypto` has no prebuilt wheel), the web app prebuilt and attached to a release, only the Chief persona offered, Funnel to the front's port. Every step written down as it's done.
3. **The installer is those steps**, safe to run twice, ending in a QR code. It tests the key with a real voice session, since listing models can pass on an account with no credit.
4. **A second phone, then update**: `huxley-users add` and `link` print a QR code; an update waits until nobody is talking.
5. **Monitoring out**, apart from the rest since it blocks nobody: the private repo first, then the Pi's `~/huxley-watch` checkout pointed at it, then alerts confirmed, and only then the deletion here. The other way round, the Pi's next `git pull` deletes the code that alerts Mario.

After that: the walkie set up from a browser, the watch app in the App Store, the People page on the owner's tailnet.

## Rules for whoever builds it

- **Funnel only the front (8790), in http mode.** Never a person's Huxley: with no device token a runtime trusts every connection, and a raw TCP Funnel would probably make a stranger look local.
- **Never `connect_secret: false` or `lan: true`** in an installed person file.
- **`huxley` starts the server** and the units run it, so it can't become the management command.
- **The memory limits assume Mario's 16 GB Pi.** Use percentages, and check that the Pi has memory cgroups on at all.
- **A container can't prove this.** User units, lingering, the clock wait and Funnel need an arm64 virtual machine and then a real Pi, with a phone on cellular.

Not verified yet: Funnel with the front's socket, an iPhone's microphone on a `ts.net` page, the Telegram build on a fresh Pi, and the cgroup default of today's Raspberry Pi OS.
