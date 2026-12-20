# Skill: rides (`huxley-skill-rides`)

Order a ride by voice: "order an Uber to the airport". Huxley asks the watch where you are, says the price and the pickup time, books only on a plain yes, and tells you what matters while you're in the app. Design and reasons: [`../rides.md`](../rides.md) (T1.71).

Built for one person's own Huxley (Mario's, on the watch app), with his own Uber account. Not in any persona by default.

## What the user gets

- **"Order an Uber to the airport"**: _"Economy from Calle 25 to Aeropuerto Vanguardia: 17,951 pesos, pickup in 4 minutes. Book it?"_
- **"Yes"**: _"Booking it. I'll tell you when a driver takes it."_, then a soft note every 3 s while Uber looks for a driver.
- **A driver takes it**: _"Juan is coming in a white Chevrolet Spark, plate ABC 123, 4 minutes away."_, and again when he's about a minute away. A driver who cancels: _"Your driver cancelled; Uber is looking for another one."_
- **The driver is there**: _"Your driver is here: white Chevrolet Spark, plate ABC 123. Your PIN is 1234."_
- **Arrived**: _"You've arrived."_, with the fare when Uber gives it.
- **"Where's my Uber?"**: the trip as it is now.
- **Away from the app**: what he missed is said when the watch connects again, built from the trip as it is then ("Your driver got there 3 minutes ago").

## Tools

| Tool                                           | What it does                                                                                                                                                                                                                                                                                                           |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ride_quote(destination, ride_type?, pickup?)` | Asks the watch for its location (`location.wanted`), finds the place near it (or a saved place), and returns the line to say: ride, from, to, price, pickup minutes, "Book it?". Never books. `pickup` only when the user named one or was asked; it is found near the last fix or the configured `area`.              |
| `ride_book(answer)`                            | Books the ride just priced, on a plain yes. Otherwise it asks again or stops, logged `rides.book_held why=`: `nothing_asked`, `stale` (over 45 s), `not_answered` (sooner than the question takes to say: the model answering itself), `unclear`, `said_no`. A price that moved over 10% is said again before booking. |
| `ride_status()`                                | The trip now: driver, car, plate, minutes, PIN. A ride booked in the Uber app is picked up and followed from then on.                                                                                                                                                                                                  |
| `ride_cancel(answer?)`                         | Asks first (with Uber's fee if there is one), cancels on a plain yes. On Uber's web page this isn't built yet: it says to cancel in the Uber app.                                                                                                                                                                      |

## The rules in code

- **A plain yes, and only his.** The words are rides' own copy of WhatsApp's check (`yes.py`): "yes", "book it", "go ahead", "sí", "pídelo", "dale". A question mark, a "no", a "wait", or anything else in the answer is not a yes.
- **Never twice.** Right before booking, the skill asks Uber for an active trip: one booked in the app, or one the skill lost track of, is followed instead, and nothing is pressed. The trip is saved as `requesting` before the button is pressed. After the press, any problem (a lost answer, the 75 s cap, the turn cut off) is "don't know": the skill says it's checking, reads the trip back from Uber, and never presses again. A press Uber never shows is `failed` 90 s later, after two readings.
- **The price as it is now.** Booking reads the price again for exactly that pickup and destination, never a cached one: over 10% off the quote, or over the cap, it's said again and nothing is pressed.
- **A fare cap** (`max_fare`): above it, the price is said and nothing is offered; it holds at booking too.
- **Cancelling costs what he was told.** If the fee changed between the question and his yes, nothing is cancelled and the new fee is asked about.
- **The place is near him.** Uber's search matches names anywhere in the world ("the airport" once found a pub in Bristol), and its results carry no coordinates. So a leading article is dropped ("the airport" is searched as "airport"), results in the pickup's city come first, and a place over 200 km away (straight line) is refused: "I couldn't find X near you". The page sometimes answers from its own suggestions without searching (a recent place) or wipes the box while it loads them: an entry it lists counts only with every word said, and a wiped box is typed again (`rides.uber.retyped`).
- **Several of a kind: he picks.** When his words name a kind of place ("the hospital", "cine", "centro comercial") and more than one in his city fits every word and the first one's kind (Uber's categories: a comic shop called "Cinemania" is not a cinema), `ride_quote` returns `choices` (up to 3) and says "I found A, B and C. Which one?" before any price (`rides.choices`). He names one and the model calls it again with that name. One that fits ("the airport": the other match is an air base), an address, or a full name goes straight to a price. A pickup said the same way asks the same.
- **The model doesn't pick the place.** The tool description says to call `ride_quote` with the destination in his words as soon as he asks, never to ask which one or assume his city from other instructions (a persona set to New York had it offering JFK in Colombia).
- **Every failure has a line**: signed out, a check from Uber, a place it can't find near him, no location, too slow (28 s cap), no browser.

## Announcements

A watcher asks Uber how the trip goes (every 10 s while searching, 15 s once matched, 60 s on the way). A trip missing from Uber's answer is read again from a fresh page before anything is concluded: then it is finished (if he was on the way) or `gone` ("Uber doesn't show your ride anymore"). Six failed readings in a row is "I lost track"; asking for the status later asks Uber again and picks the trip back up. A change worth saying (a driver, a driver about a minute away, a driver who cancelled, arrived, finished, no driver, gone, lost track) is one announcement through `inject_turn_and_wait` (key `rides:trip`, 90 s expiry). Each change is announced once; one that wasn't heard waits for the watch's next `device` event, then is said as the trip is at that moment. An ended trip is told for 30 minutes. A status he asks for withdraws the same news still waiting to be announced, so he doesn't hear it twice.

## Config

```yaml
skills:
  rides:
    provider: uber_web # or fake
    ride_type: Economy
    max_fare: 40000 # currency units; above it, only the price is said
    max_accuracy_m: 150 # a worse fix asks where to pick you up
    places: # "home", "my office": name to coordinates
      home: { lat: 0.0, lng: 0.0 }
    area: { lat: 0.0, lng: 0.0 } # optional: before the first fix, where a pickup said by name is searched
    uber: { locale: es-CO, timezone: America/Bogota } # optional overrides
```

Nothing in it is one person's by default: Uber's page opens in the persona's language (`en`, `es`; checked on the real page with the same prices, ride names in that language) on the person's clock (the process `TZ`, which huxley-front writes from their zone), and the last location the watch gave is kept (`last_fix` in the skill's storage), so a pickup said by name ("pick me up at the bakery") is searched near it even with no fix now or after a restart. `area` only matters before the first fix.

`provider: fake` runs a scripted Uber (`fake: {search_s, to_pickup_s, wait_s, trip_s, delay_s, fault}`; faults `no_driver`, `unknown`, `signed_out`, `challenge`) for smoke tests.

**Secrets**: `uber_session` (Playwright's storage state, JSON) in the persona's secrets for `rides`. Uber rotates cookies; the skill writes it back as it goes. Made on a computer with a screen by [`scripts/rides_login.py`](../../scripts/rides_login.py) (T1.77): the person signs in themselves in a Chrome (else Edge, else Playwright's Chromium) window on a temporary profile, it keeps Uber's cookies only (a Google or Apple sign-in leaves theirs in the same browser) and pipes them over ssh to `huxley-users secret set PERSON rides uber_session`, which waits until they're idle, stops their Huxley, writes the file and starts it (so an open browser can't save the old session over the new one). Not on the Pi itself: its browser has no screen, and Uber's sign-in answers that with Cloudflare's bot check, which Huxley doesn't get around. Whoever can ssh into the machine can set or read this session.

**Install**: `install.sh` does it (T1.77); by hand, `uv sync --all-packages --extra web`, then `uv run playwright install chromium-headless-shell` (and `sudo .venv/bin/playwright install-deps chromium-headless-shell` on a bare system). Chromium takes 370 to 560 MB while in use, so behind huxley-front the person needs `memory_mb: 1024` (the `home` preset has it, for someone on their own server) or `protected: true`. It closes after 5 minutes unused.

## Logs

`rides.setup`, `rides.location_wanted` / `rides.location_answered` (accuracy, age, error; never the position), `rides.quoted`, `rides.asked`, `rides.over_cap`, `rides.book_held`, `rides.booking`, `rides.booked`, `rides.book_unknown`, `rides.price_changed`, `rides.trip was= now=`, `rides.announced headline= outcome=`, `rides.device`, `rides.status_failed`, `rides.failed kind=`, and `rides.uber.*` for the page (browser started and closed, searched, quoted, pressed, requested). No coordinates, URLs or session in any of them. Failures keep a screenshot in `<persona data>/rides/`; every `GetStatus` with a trip is appended to `<persona data>/rides/trace.jsonl` with positions, pictures and links removed, to check the status reading against the first real rides.

## Checking it

```bash
uv run --package huxley-skill-rides pytest server/skills/rides/tests
uv run python scripts/rides_quote.py --to "Aeropuerto Vanguardia"   # a real quote, never books (--locale en: the page in English)
uv run python scripts/rides_quote.py --status                        # the trip Uber shows now
```
