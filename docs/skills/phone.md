# Skill: phone (`huxley-skill-phone`)

**Status**: built 2026-12-09 (T1.65). In the Abuelo persona.

The user's phone, as a small app on it reports it. Made for a user whose voice
device reaches the server through the phone's Wi-Fi hotspot: when the phone's
battery dies the device goes offline with it, and a blind user can't see a
low-battery warning on a screen.

## Where the data comes from

[`clients/hotspot-keeper`](../../clients/hotspot-keeper/) (an Android app that
also keeps the hotspot on) sends the event `phone.status` to the server's
[`GET /events/<event>`](../protocol.md#http-events) route, with its own token
(`HUXLEY_EVENT_TOKEN`), over mobile data, so it arrives even while the hotspot
is off. It reports on every check (every 15 min at most apart), at once on
plugging or unplugging the charger, on a change of percentage (at most once a
minute), and after each attempt to switch the hotspot on. When the phone is
the voice device (T1.67), each press also sends `phone.status` over its voice
socket (`client_event`, `reason` = `press`, with `pct`, `plugged` and
`battery`), so "¿cuánta batería?" is known even right after a server restart.

| Field | Meaning |
| --- | --- |
| `schema` | 1 |
| `pct` | 0-100; -1 unknown |
| `plugged` | `none`, `ac`, `usb`, `wireless`, `dock`, `unknown` |
| `battery` | `charging`, `discharging`, `full`, `not_charging`, `unknown` |
| `hotspot` | `on`, `off`, `disabled` (kept off on purpose, no walkie: `hotspot.sh off`; no warning), `unknown` |
| `failures` | failed attempts to switch the hotspot on since the last success |
| `version`, `uptime_s`, `reason` | the app's version, the phone's uptime, why this report |
| `assistant` | who answers the power-button hold: `huxley`, `gemini` (assistant mode with no server), `off` (assistant mode not on); logged only |

## What it does

"Charging" means plugged in, the phone says charging (or full), and the level
isn't falling: plugged in yet 3 points below its level since it last rose
(below 90 %, since a full phone dips a little on its charger) is a charger
that can't keep up (weak charger, loose cable), and counts as not charging.

- **Reminders.** At 20, 10 and 5 % (`remind_at`; `[]` turns them off, for a
  phone whose own app says it, as Abuelo's does) on the way down, while the
  phone isn't charging, once each: "El teléfono tiene N por ciento de
  batería; conéctalo al cargador" (the model words it; at the lowest
  threshold it adds that the phone is about to switch off; plugged in but
  draining, it asks to check the charger is firmly in instead). A jump past
  two thresholds says it once, at the lower. Taken off the charger, the
  thresholds above the level apply again (unplugged at 25 %: all three; a
  cable flapping at 18 % re-arms nothing). Charged back to 30 % (`rearm_at`),
  they all apply again even if the unplug was never seen. The lowest
  threshold said is kept in the skill's storage, so a server restart in the
  middle of a discharge doesn't repeat it.
- **Evening.** From 20:00 (`evening_at`) until quiet hours, once a night,
  if the phone is below 50 % (`evening_below`; 0 turns it off) and not
  charging: "déjalo cargando esta noche". Phones mostly run flat overnight,
  and a nudge before bed beats a 5 % warning at 3 am. A threshold due at the
  same report wins.
- **Quiet hours.** 22:00-07:00 (`quiet_hours`; `off` for none), in
  `timezone` (default America/Bogota): no reminders. A threshold crossed in
  the night is said at the first report after 07:00, with the level then.
- **Said when heard.** Each reminder is a proactive turn that waits for a
  listener (the walkie may be switched off) and is dropped after 30 min: the
  next threshold says it with a newer number. Plugging the phone in withdraws
  a reminder still waiting to be said.
- **Closing the loop.** When the phone starts charging after a reminder the
  user actually heard (delivered, not expired or withdrawn), one short line:
  "ya está cargando" (dropped after 5 min). Never otherwise.
- **The tool** `get_phone_battery`: `{known, percent, charging}`, plus
  `plugged_in_but_not_charging` when draining on a charger and
  `minutes_since_report` when the last report is older than 20 min. With
  no report yet, `known: false` and a note: say it can't tell right now,
  never send the user to the screen (the model did, on the phone). The
  walkie's own battery is the system skill's `get_battery`; the persona
  prompt tells the model which is which, and a persona whose device is the
  phone hides that tool (`system: {battery: false}`).
- **Calls by name** (`calls: true` only; T1.67): the tool
  `call_phone_contact(name)` sends `server_event phone.call {id, name}` to
  the connected client. The phone's app, when it is that client (its
  assistant mode, [hotspot-keeper](../../clients/hotspot-keeper/README.md)),
  matches the name against the phone's own contacts and answers at once
  with `client_event phone.call_result {id, status, name?, candidates?}`,
  `status` one of `dialing`, `confirm`, `ambiguous`, `not_found`,
  `no_permission`. The app dials without asking only for the whole name, or
  when every word said is a word of one contact's name; part of a name, or a
  name that only sounds like it (Spanish spellings: b/v, s/z, ll/y, g/j,
  silent h, one letter off), is `confirm`. The tool returns `{calling,
  note}` (the call starts once the answer has been said), `{confirm, note}`
  (ask "¿Llamo a …?" and call again with exactly that name), `{ambiguous,
  candidates}` (at most 5; ask which), `{found: false}` (ask for the name
  again; never how it is saved, since he can't see the phone), or `{ok:
  false, why}`. No answer in 5 s means the client isn't the phone
  (a walkie): `{ok: false}`, no call from here, and `server_event
  phone.call_cancel {id}` tells a phone that answers late not to dial
  anyway. Only the name asked travels;
  the contact list never leaves the phone. Off by default, since on a walkie
  persona the tool could only ever say no.
- **Nothing spoken about the hotspot**: if it is off the walkie is offline
  and can't hear anyway. `phone.hotspot_off` is logged for the caregiver's
  alerts.

## Config

```yaml
phone:
  remind_at: [20, 10, 5]
  rearm_at: 30
  evening_at: "20:00"
  evening_below: 50
  quiet_hours: "22:00-07:00"
  timezone: America/Bogota
  calls: false        # true: offer call_phone_contact (the phone is the device)
```

## Server setup

The server's `.env` needs `HUXLEY_EVENT_TOKEN` (the token the phone app was
built with) and `HUXLEY_EVENT_NAMES=phone.status`; without both the route is
off and the skill never hears from the phone.

## Logs

`phone.setup` (config, `warned` restored), `phone.status` (every report:
`pct`, `plugged`, `battery`, `charging`, `hotspot`, `failures`, `version`,
`reason`, `warned`, `quiet`, `say` = `remind`, `draining`, `evening`,
`charging` or null), `phone.said` (`key`, `outcome` = `delivered`, `expired`,
`dropped`, `withdrawn`), `phone.status_bad`, `phone.hotspot_off`,
`phone.battery_query`, `phone.call` (`id`, `status` = the app's, or
`no_phone` on the timeout; `candidates` count; `ms`). The server also logs
every report as `client.phone.status` with `via=http`, and each call answer
as `client.phone.call_result`.
