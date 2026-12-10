# huxley-skill-phone

The user's phone, as Huxley sees it: its battery and charger, reported by a
small app on the phone ([`clients/hotspot-keeper`](../../../clients/hotspot-keeper/)).
Made for a user whose voice device reaches the server through the phone's
Wi-Fi hotspot, so a flat phone takes the device offline too.

- Reminds the user to charge the phone, once at 20 %, 10 % and 5 % on the way
  down while it isn't charging (a charger that can't keep up counts as not
  charging), once in the evening if it is low, never in quiet hours, and
  confirms in one short line when it goes on a charger after a reminder he
  heard.
- Answers "how much battery does my phone have?" (`get_phone_battery`).

The phone sends `phone.status` to the server's [`/events`](../../../docs/protocol.md#http-events)
route; see [`docs/skills/phone.md`](../../../docs/skills/phone.md).

## Config

```yaml
phone:
  remind_at: [20, 10, 5]   # percent, once each on the way down
  rearm_at: 30             # charged back to this, the reminders apply again
  evening_at: "20:00"      # one nudge a night to leave it charging...
  evening_below: 50        # ...if below this (0: off)
  quiet_hours: "22:00-07:00"
  timezone: America/Bogota
```

## Tests

```bash
uv run --package huxley-skill-phone pytest server/skills/phone/tests
```
