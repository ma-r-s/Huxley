# Rides from the watch (T1.71)

**Status**: built 2026-12-20 (build order 1 to 5: location, the skill on `FakeRides`, `UberWeb` quote and search checked against Uber with his session); booking through the page is untested until the first real ride. The skill as built: [skills/rides.md](./skills/rides.md). Design 2026-12-19, after a critic pass (changes at the end). **For**: Mario's own Huxley (huxley-front, `mario`), on the watch app. **Research**: [research/uber-rides.md](./research/uber-rides.md) (why there is no API route).

The goal: on the watch, "order an Uber to the airport", and Huxley knows where you are, says the price, books on a plain yes, and tells you what matters until you're there.

## The conversation

| #   | You                             | Huxley                                                                                                                            | Meanwhile                                                         |
| --- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| 1   | "Order an Uber to the airport." | (waiting blips) "An Economy from Av. 40 #10 to Aeropuerto Vanguardia, Villavicencio: 14,900 pesos, pickup in 5 minutes. Book it?" | The watch's location, asked for; Uber's own place search; a quote |
| 2   | "Yes."                          | "Booking. I'll tell you when a driver takes it."                                                                                  | Booked; a soft searching tone every few seconds                   |
| 3   |                                 | "Juan is coming in a white Chevrolet Spark, plate ABC 123, 4 minutes away."                                                       | Driver found; the tone stops                                      |
| 4   | "How far is he?"                | "2 minutes."                                                                                                                      | Status on demand                                                  |
| 5   |                                 | "Your driver is here." / "You've arrived. 14,900 pesos on the Visa."                                                              | Spoken on each change that matters                                |

**Away from the app**: nothing is said to nobody. When the app comes back, you hear the trip **as it is now**, once, built at that moment ("Your driver arrived 2 minutes ago: white Spark, ABC 123"), never a backlog. No push notifications, no iPhone app: Huxley talks when you're in it. Uber's own iPhone notifications, mirrored to the watch, stay the safety net while you're away.

## Three layers

```
watch app ──location──▶ huxley (framework) ──client_event──▶ rides skill ──RideService──▶ UberWeb (browser) │ FakeRides │ UberMcp (later)
   mechanism: a device fact        unchanged                 conversation + trip          provider
```

### 1. Location: a device fact, asked for when needed

A mechanism, not a rides feature: anything "near me" can use it later (weather, search).

- **Asked, not pushed**: `ride_quote` sends `server_event location.wanted {id}` (`ctx.emit_server_event`, exists today); the watch answers `client_event location {id, lat, lng, accuracy_m, age_ms}`. GPS runs and his position leaves the watch only when a ride is being quoted. `age_ms`, not a timestamp, so freshness never depends on two clocks agreeing. The request overlaps the browser's start, which is the slower of the two.
- **Watch**: CoreLocation `requestLocation()` on `location.wanted`; a when-in-use usage string, no entitlement, so free signing still works. Denied permission or no fix in 8 s: it answers `{id, error}`. `Wire.swift` sends `client_event` data as `[String: String]` today, so the numbers go as strings or the type widens.
- **Front**: `location` added to `CLIENT_EVENT_RE` (`server/front/src/huxley_front/proxy.py`), else it's dropped as `front.rx.dropped`.
- **Server**: skills read it with `ctx.subscribe_client_event("location", ...)`. One generic change: the `client.<event>` log spreads `data` into the line (`server.py`), so fields named `lat` and `lng` are logged as present, never their values, for any event.
- **Not** an SDK `ctx.location()`: subscribing already does it. A second skill using it is the time to promote it.
- No fix, or a fix worse than about 150 m: "Where should it pick you up?". The pickup street is always said in the quote, so a wrong fix is heard before the yes.

### 2. The skill: `huxley-skill-rides`

Owns the conversation and the trip; knows nothing about browsers.

**Tools**

| Tool                                  | Does                                                                                                                                         | Never                                                  |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `ride_quote(destination, ride_type?)` | Asks the watch where you are, resolves the place near you, quotes: pickup street, place, price, wait, and the card if it isn't the usual one | Books                                                  |
| `ride_book(answer)`                   | Books the open quote on a plain yes                                                                                                          | Books without a quote, on anything but a yes, or twice |
| `ride_status()`                       | The trip now: who, car, plate, minutes                                                                                                       |                                                        |
| `ride_cancel(answer)`                 | Says the fee from Uber's own cancel screen first, cancels on a plain yes                                                                     | Assumes cancelling is free                             |

**Nothing is booked without a plain yes, in code.** The same rule as WhatsApp's send (`docs/skills/whatsapp.md`), copied, not shared: the quote is held for 45 s; a `ride_book` sooner than the question takes to say is the model answering itself; the `answer` must be a plain yes from rides' own allow-list ("sí", "pídelo", "yes", "book it"). The copy names the WhatsApp original; a third user is when it moves into the SDK. Known limit, as for WhatsApp: `answer` is the model's report of what was said, so a yes meant for another skill's question inside those 45 s could book. Short window, the pickup and price said aloud, and nothing else asks a question in that window today.

**Booking can't happen twice.** `requesting` is written to storage before "Pedir" is pressed. Anything that goes wrong after the press means "don't know": read Uber's active trip, never press again, never say "try again". A restart that finds `requesting` reads the active trip the same way. One lock around the browser page: the watcher, `ride_status` and `ride_cancel` take turns.

**Trip states**: `quoted → requesting → matched → arriving → on_trip → finished`, or `no_driver`, `cancelled` (by you or the driver), `failed`, `unknown` (lost Uber's view mid-trip: "check the Uber app", said once). Kept in `ctx.storage`, so a restart picks the trip back up.

**The watcher** (a background task while a trip is open) asks the provider every 10 s while searching, every 15 s once matched, every 60 s on the trip.

- **While he's in the app**: a change worth saying becomes one announcement through `inject_turn_and_wait` in a spawned task (never awaited inside the poll loop), with a short expiry (90 s) and the `rides:trip` key. When it's heard, the watcher compares what was said with the state now and says the difference if there is one. WhatsApp's `_announce` (`server/skills/whatsapp/src/huxley_skill_whatsapp/skill.py`) does exactly this; same shape.
- **When he comes back**: the watch sends `client_event device` on every new connection, and the front already lets it through. The skill subscribes to it and, if a trip is open and its state changed since he last heard it, builds the line then, from the state at that moment. No long-queued text: a line queued at arrival could never say "arrived 2 minutes ago".
- **"Heard" has to be true**: through the front it wasn't (T1.72, fixed 2026-12-20: the server's ping now goes through to the watch). The next-connection line stays the backstop.

What gets said: driver found (name, car, colour, plate, minutes), about a minute away, arrived, driver cancelled (and that it's looking again, if Uber does), no driver, finished (price). Not said: every minute of the countdown, "trip started".

**The searching tone** (Mario asked for it: "some tones just to know it's thinking"): `ride_book` returns an `AudioStream`, one soft note every 3 s, that ends itself when the watcher sees a driver or a failure, or after 6 minutes. It must end itself: a mixable stream only ducks under an announcement. While it plays, other skills' ordinary announcements wait their turn; fine for a few minutes. To measure: whether a playing stream also keeps the watch's connection alive with the wrist down.

**Guards**

- A fare cap (config, pesos): above it, it says the price and doesn't offer to book.
- One open trip at a time.
- The price at booking time must match the quote (within 10%), else it says the new price and asks again.
- A quote takes at most 28 s (built 2026-12-20; 25 s in the design), with a spoken line if it can't (the waiting cue stops at 30 s, and the runtime has no tool timeout). The browser stays warm while a ride is being set up.
- No coordinates in tool results or logs, and no Uber URLs in logs (they carry coordinates).
- Every failure has a spoken line; nothing fails silently.

**Config**: `ride_type` (default Economy), `max_fare`, saved places (`home`, `work`: name to coordinates), language texts (en, es). Enabled in **one persona only**: storage and secrets are per persona, so a persona switch mid-trip would lose the trip.

### 3. The provider: `RideService`

```python
class RideService(Protocol):
    async def warm(self) -> None: ...  # the browser starts while the watch finds its fix
    async def search(self, query: str, near: Point) -> Place: ...  # Uber's first answer
    async def quote(self, pickup: Point, to: Place) -> Quote: ...  # every ride with a price
    async def book(self, quote: Quote, ride: str, *, max_price: int | None = None) -> TripRef: ...
    async def status(self, *, fresh: bool = False) -> TripState: ...  # the active trip, if any
    async def cancel(self, *, confirm: bool, fee: str | None = None) -> CancelResult: ...  # False: the fee only
    async def close(self) -> None: ...
```

As built (2026-12-20): the skill picks the ride type from the quote, so `quote` takes none; `status` and `cancel` act on the one active trip, as Uber's page does.

Shaped like Uber's own Rides MCP tools (estimate, book, cancel), so the day Uber opens booking it's a new implementation and a config line.

- **`FakeRides`**: a scripted timeline (searching 20 s, matched, arriving, finished), with faults on demand (no driver, unknown after the press, signed out). Every test and the PWA smoke run on it.
- **`UberWeb`**: m.uber.com in headless Chromium (Playwright), with Mario's own session. It uses the page the way a person does, and reads the data the page itself fetches (`page.on("response")`) rather than Spanish text on screen:
  - **Quote**: open `/go/product-selection?pickup=…&drop[0]=…` with plain coordinates. Checked 2026-12-19: raw `{latitude, longitude}` works for both ends; Uber turns the pickup into a street ("Av. 40 #10") and snaps the drop to the place. Options come from the page's `Products` call: name, price, pickup minutes.
  - **Search**: the page's own destination box, answered by Uber's `PudoLocationSearch`, ranked near the pickup ("Parque Los Fundadores" gave Villavicencio first, then Bogotá).
  - **Book**: press "Pedir <ride type>". Expect a confirm-pickup screen after it and handle that one; anything else unexpected stops the flow.
  - **Status**: the page polls Uber's `GetStatus` itself; read its answers.
  - **Session**: Uber rotates cookies, so the session is written back after every use. A lost session is not a redirect: Uber still draws the trip and lists the rides, and hides the prices behind a "Inicia sesión para ver" box. That box means signed out.
  - **Waiting**: wait for the priced rides or that box, never for the network to go quiet (the map polls forever).
- **`UberMcp`** (later): Uber's Rides MCP once `book_ride` ships and is open to individuals.

**Where the browser runs**: inside the skill's process on the Pi, launched when a quote is asked and closed 5 minutes after the trip ends. Preconditions: Mario's person file has `protected: true` (a guest's Huxley is capped at 400 MB and Chromium would get the whole Huxley killed mid-trip), and the spike measures Chromium's memory on the Pi. Playwright is an optional extra of the skill, so nobody else's install pulls it; the browser itself is an install step on the Pi. A separate service only if restarts mid-trip turn out to hurt; `RideService` is the seam for it.

**Mario's session**: he signs in once in a visible window on the Mac (`login`, his SMS code, never typed by Huxley). The saved session goes to the Pi under the skill's secrets. When Uber ends it, the skill says "Uber signed me out; sign in again on the Mac".

**No tricks**: a plain browser, no stealth plugins, no faked fingerprints. A check, a sign-in page or anything unexpected stops the flow with "Uber wants a check I can't do; use the Uber app", logged with a screenshot kept on the Pi. Driving the site with a script is outside what Uber's terms allow; it's Mario's account for his own rides, and the risk is Uber flagging it.

## What isn't known yet (in this order)

1. **Headless with his session**: does m.uber.com quote with no check once signed in? Free to test (quotes only). [`scripts/uber_web_spike.py`](../scripts/uber_web_spike.py). **Signed out, answered 2026-12-19**: no check from Uber, headless, on the Mac and on the Pi (Ubuntu 24.04 arm64, Playwright's headless Chromium, no extra system packages). Same page both places: pickup street, destination, route and rides, prices behind the sign-in box. On the Pi: page 1.2 to 1.5 s, search by name 6 to 7.5 s (mostly the page becoming usable and Uber's suggestions), rides 0.3 to 0.7 s: about 3 s a quote by coordinates, about 9 s by name, inside the 25 s cap. Chromium 333 to 368 MB (proportional memory), so `protected: true` is needed, as expected. Search ranked the Villavicencio park first again. **Signed in, answered 2026-12-19** (he signed in with Apple in `login`; the saved session then worked headless on both machines, copied to the Pi as is): no check, prices for all five rides (Prioridad, Economy, Espera y Ahorra, Moto, Envíos Moto) with pickup minutes, written `$ 15.993` (the parser takes that and `15.993 COP`). On the Pi: 7 s by coordinates, 17 s by name (search 9.7 s, prices 5.4 s), inside the 25 s cap but not by much, so the skill says "looking" first. Chromium 372 to 564 MB signed in. Booking ("Pedir") is still untested and stays so until he says yes to one real ride.
2. **How long the session lasts** before Uber asks to sign in again.
3. **After "Pedir"**: the confirm-pickup screen, what the page shows while searching and once matched (driver, car, plate, minutes), and through to the end. Needs one real ride, on Mario's explicit OK each time.
4. **Cancelling**: the free window and fee in Colombia, and how Uber's cancel screen says it.
5. **Watch location**: how long a fix takes, with and without the iPhone near. In the simulator: answered, denied and `no_fix` (8 s) all work. The first ask shows the permission prompt and the 8 s run while it's up, so the very first ride likely gets "where should it pick you up?".
6. **The tone and the wrist**: whether a playing stream keeps the watch's connection alive with the wrist down.

## Build order

1. The spike: quote headless on the Mac, then on the Pi (time and memory). Done 2026-12-19.
2. T1.72: the front passes the "heard" check through to the watch. Done 2026-12-20.
3. Watch location on demand, front allowlist, private log fields, protocol doc. Done 2026-12-20.
4. The skill on `FakeRides`: tools, the yes check, the booking guard, watcher, return line, tone, storage, tests. Done 2026-12-20 (84 tests, after the critic below).
5. `UberWeb` quote and search (done 2026-12-20: 6.3 s a quote by name on the Mac through the skill's own code, `scripts/rides_quote.py`); book and status written from Uber's own query fields, checked against the first real ride's trace.
6. Enabled in Mario's person file only, with `protected: true`.

## Not doing

Push notifications, an iPhone app, Uber's API (closed), booking for someone else, scheduled rides, stealth.

## First try from the watch (2026-12-20): what changed

Mario asked "How much is an Uber to the airport?" on the watch. The quote never ran: his Huxley's persona was set to New York (news, timezone), and the model asked "JFK, LaGuardia or Newark?" three times instead of calling `ride_quote`. Tried by hand, "the airport" from Villavicencio found The Airport Tavern in Bristol (Uber matches names worldwide; its results have no coordinates), and some searches never ran because the page wiped the box. Fixed: the tool description (call it at once, in his words, never assume a city), the search (article dropped, his city first, over 200 km refused, the page's own list read only with every word, a wiped box retyped), and his timezone set to Bogotá. Checked on the real page: 10 of 10 searches right, "JFK airport" refused at 4,064 km.

Then Mario asked whether places like "the hospital" or "the cinema" needed a bigger idea: look things up first, propose, then confirm. Not a new tool or a separate search step: the quote already searches, so it now stops and asks when several places of that kind are near him ("I found A, B and C. Which one?"), and quotes at once when one fits. On the real page: "the hospital", "cine" and "centro comercial" ask among three; "the airport", "the mall" and a full name price straight away. A search by what a place offers (an open pharmacy, the nearest emergency room) is a different question that Uber's search can't answer; a maps lookup belongs there if it is ever wanted.

## Critic pass on the build (2026-12-20): what changed

- **The price check before pressing** reused the quote's cached prices (kept 60 s, while a yes is taken for 45 s), so it never saw a new price; and a second quote to the same place from elsewhere could reuse the first pickup's page. Booking now always reads the price again for exactly that pickup and destination, and quotes match the pickup as well as the destination.
- **An active trip at Uber is checked right before pressing**, so `failed`, `unknown` or a trip booked in the app can't lead to a second ride; `ride_status` asks Uber again after `failed`, `unknown` or `gone` and picks the trip back up.
- **One reading without the trip is not the end**: two in a row, the second from a fresh page. The ending inferred from it is `gone` ("Uber doesn't show your ride anymore"), never "cancelled", which is only what he cancels himself. The 90 s grace for a press never seen runs from the press.
- **Cancelling checks the fee he was told**; the fare cap holds at booking (it could be passed by up to 10%).
- **A driver cancelling and "about a minute away" are said** (they were in this design and missing from the build).
- **A booking cut off mid-turn is still followed**, a failure inside the watcher counts as a missed reading instead of stopping it, and asking for the status or the watch reconnecting starts a watcher if none runs.
- **The same news isn't said twice**: a status he asks for withdraws the queued announcement of it.

## Critic pass (2026-12-19): what changed

A fresh reviewer read the first draft against the code. Taken:

- **"Heard" through the front is false** (`proxy.py:368` answers the server's ping itself): filed as T1.72; the return line is built on the next connection, not queued for hours.
- **Double booking**: `requesting` before the press, "don't know" never retried, one lock on the page.
- **Announcements**: `inject_turn_and_wait` in a spawned task, the WhatsApp `_announce` shape, instead of a bare `inject_turn` that can't tell heard from dropped.
- **Location on demand**, not at every press; private log fields generic, not a `location` special case; `age_ms`.
- **The yes check copied, not extracted**: rides' words differ, the SDK holds no language data, and extracting would change grandpa's WhatsApp sending for Mario's feature. Window 45 s, not 120.
- **Browser in-process** only with `protected: true` and a memory measurement; Playwright an optional extra.
- **First-ride details**: the card, the confirm-pickup screen, a 25 s quote cap, reading the page's data instead of its text, writing the session back, one persona only.

Kept against the critic: the searching tone, because Mario asked for it; it ends itself and is measured.
