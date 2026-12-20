# huxley-skill-rides

Order a ride by voice: "order an Uber to the airport". Huxley finds where
you are (the watch app's location), says the price and the pickup time,
books it only on a plain yes, and tells you what matters (driver, car,
plate, minutes) while you're in the app.

- Design: [`docs/rides.md`](../../../docs/rides.md)
- Skill doc: [`docs/skills/rides.md`](../../../docs/skills/rides.md)

Providers:

- `uber_web`: Uber's own web page in a headless browser, with your own
  session. Needs the `web` extra (`uv sync --all-packages --extra web`) and
  `uv run playwright install chromium-headless-shell`.
- `fake`: a scripted Uber for tests and smoke runs.

```bash
uv run --package huxley-skill-rides pytest server/skills/rides/tests
```
