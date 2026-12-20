# Uber rides from Huxley: research

**Date**: 2026-12-19 · **Probe**: [`scripts/uber_probe.py`](../../scripts/uber_probe.py) · **Question**: how hard is it for Huxley to take someone from and to places with Uber?

## TL;DR

- **There is no open door.** Uber has no public way for a third-party app to book rides for whoever uses it. Booking (`request` scope) is a privileged scope that needs Uber's review ("Full Access") before anyone but the developer can use it.
- **The side door is shut (tested 2026-12-19).** The scopes page still says privileged scopes work without review for the app's own developer and up to 5 registered developers. In practice a new app on Mario's account gets no scopes at all, for either grant type, and the dashboard says to contact an Uber business development representative. Nothing about Uber rides works from Huxley without Uber saying yes.
- **Uber's own agent route isn't there yet.** The official Uber Rides MCP server (the one in Claude's and ChatGPT's connector lists) does fare estimates only; booking, payment methods and cancel are "coming soon", it is a developer preview behind an allowlist, and its listing says United States only.
- **The business route has the right shape but a gate.** Uber Central's Guest Rides API books for someone who has no app (name, phone, pickup, dropoff) and texts them updates. It needs an Uber for Business account and Uber allowlisting the app.
- **Agents booking Uber is barely a thing.** On the Q3 2026 earnings call Uber's CFO said agents booked 4 rides in Halloween week, against about 320 million trips.
- **Uber works in Villavicencio** (city page, and the April 2026 expansion to 1,100 Colombian municipalities), under Colombia's "car rental with driver" model.

**Effort if Uber grants access**: about 4 to 5 days for a `rides` skill.
**Without Uber's yes**: half a day for the deep-link route (a person confirms the ride on their phone), nothing more. The API calls are the easy part; the work is saying the right things at the right time while a car is on its way.

## The six routes

| Route                           | What it is                                                            | Who can use it                                                           | Books a ride?               | Effort                      | Verdict                                 |
| ------------------------------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------ | --------------------------- | --------------------------- | --------------------------------------- |
| Riders API, own account         | `POST /v1.2/requests` with the `request` scope                        | Nobody without Uber's approval: a new app gets no scopes (tested) | Yes | 4-5 days | **Closed** |
| Riders API, Full Access         | Same API for any Uber user                                            | Needs Uber's review: privacy policy, screenshots or a video walk-through | Yes                         | Same + review               | Unlikely for a hobby project            |
| Guest Rides API (Uber Central)  | A business books for a guest with no app; guest gets SMS              | Uber for Business customers Uber allowlists                              | Yes                         | 4-5 days + business account | Ask Uber: closest fit for a caregiver   |
| Uber Rides MCP                  | Uber's official agent connector                                       | Allowlisted developers (`3p.rides.mcp` scope)                            | **Not yet**: estimates only | Hours, later                | Watch it                                |
| Deep link to a person           | `m.uber.com/ul/?action=setPickup&...` prefilled, a human taps Confirm | Anyone                                                                   | Through a human             | Half a day                  | Fallback with a caregiver in the loop   |
| Driving m.uber.com in a browser | Unofficial automation (community MCP servers do this)                 | Anyone, against Uber's terms                                             | Yes, until it breaks        | Days, forever               | **No**: ToS, account bans, 2FA, fragile |

Uber also runs a newer partner platform (third-party rides demand, with its own booking API and the MCP server on top). Onboarding goes through an Uber contact, and its pages are marked confidential, so it is out of reach until Uber says yes to a partnership.

## Riders API, in detail

- **Endpoints that matter**: `GET /products` (what's available at a point), `POST /requests/estimate` (fare with a `fare_id` the request then uses, plus pickup ETA), `POST /requests`, `GET /requests/{id}` (status, driver, vehicle, location), `DELETE /requests/{id}` (cancel), `GET /requests/{id}/receipt`.
- **Auth**: OAuth authorization code at `auth.uber.com/oauth/v2/authorize`. Tokens last 30 days and come with a refresh token. Server tokens are no longer issued, so even `/products` needs a user token now.
- **Sandbox**: `sandbox-api.uber.com` takes the same production tokens; requests there are simulated and can be pushed through states by API. The probe's `ride` command only ever uses the sandbox.
- **Limits**: `POST /requests` is 100 an hour. One active ride per account.
- **Who rides**: the account that signed in. The API has no "ride for someone else" field, so if grandpa rides on Mario's account the driver sees and calls Mario. Grandpa with his own Uber account, registered as one of the 5 developers, would fix that.
- **Risk**: this is the old API. Uber's new work is the partner platform and the MCP server, and the docs already say server-token support is going away "in the near future". The `request` scope could follow without much notice.

## What a skill would need (if the probe says yes)

1. **Sign-in once per Huxley**: the probe's OAuth flow, its token stored through `ctx.secrets`, refreshed before the 30 days run out.
2. **Places by name, not addresses**: "casa", "la clínica", "donde mi hija" with coordinates in persona config. Spoken addresses through a geocoder are where wrong pins come from.
3. **Quote, say it, then book**: `ride_quote` says car type, price and wait in one sentence; `ride_request` only after a spoken yes, with the `fare_id` from the quote so the price can't change under him.
4. **A trip watcher**: poll `GET /requests/{id}` every 15 to 30 s and `inject_turn` on the moments that matter: car assigned (colour, make, plate, minutes), arriving, driver cancelled or nobody accepted, trip over. Polling avoids exposing a webhook.
5. **Cancel**: say the fee before cancelling.
6. **Every failure out loud**: no cars, outside the area, payment declined, sign-in expired.

## Not an API question

For a 90-year-old who can't see and forgets, the hard parts are off the screen: someone has to get him to the car and check the plate, the driver will phone the rider's number, and a pickup pin a block off is a real problem for him. Whether grandpa should be sent alone, or this is for other people's Huxleys, decides which route is worth building.

## Probe results

**2026-12-19, developer.uber.com with Mario's account (Chrome):**

- The dashboard's Create Application flow has four steps: API suite, organization, application, next instructions. The 24 suites are partner products (Eats Marketplace, Uber Pay, Family, Financial Services, 3PL Consumer APIs, ...); there is no Riders or Ride Requests suite. "Others" is described as the suite to pick "if no other API Suite is valid". Each app also asks Testing or Production.
- An app needs an organization: a name, a postal address of at least 5 words and an email.
- The old create page (`/dashboard/create`) returns 404.
- The Riders introduction page carries the banner: access "requires approval from Uber", contact "your Uber Business Development representative".

Then created an organization ("Huxley") and a test app under "Others":

- The app is a **TEST APP** with a client secret and a 30-day token TTL. Uber's next steps: sign the organization's API legal agreement for sandbox access, finish the integration, request verification (a queue of variable length), and only then create a production app.
- **Access Token tab, Authorization Code**: "Your application currently does not have access to Authorization Code scopes", contact "your Uber business development representative". No `profile`, no `request`: nothing can sign in as Mario.
- **Client Credentials**: the same message, no scopes.
- **Agreements tab**: "No agreements for this application", so there is nothing to sign that would unlock even the sandbox.

`scripts/uber_probe.py` therefore can't run: its `auth` step needs the `profile request` scopes. It stays for the day Uber grants them.

**Verdict**: every working route needs Uber's approval (Riders, Guest Rides, or the Rides MCP once it books). Until then, only the deep link with a person confirming works.

## Sources

- Uber Riders API: [introduction (approval banner)](https://developer.uber.com/docs/riders/introduction), [change log](https://developer.uber.com/docs/riders/change-log), [scopes](https://developer.uber.com/docs/riders/guides/scopes), [API reference](https://developer.uber.com/docs/riders/references/api), [ride request tutorial](https://developer.uber.com/docs/riders/ride-requests/tutorials/api/curl), [sandbox](https://developer.uber.com/docs/riders/guides/sandbox)
- Guest Rides: [introduction](https://developer.uber.com/docs/guest-rides/introduction), [build guide](https://developer.uber.com/docs/guest-rides/guest-ride-api-build-guide/overview), [sandbox](https://developer.uber.com/docs/guest-rides/guides/sandbox)
- Uber Rides MCP: [introduction](https://developer.uber.com/docs/third-party-rides-demand-mcp/introduction), [getting started](https://developer.uber.com/docs/third-party-rides-demand-mcp/getting-started), [directory listing review](https://agentman.ai/agentskills/connections/mcp-server/uber)
- Deep links: [introduction](https://developer.uber.com/docs/deep-linking)
- Usage: [Thurrott, 2026-11-06](https://www.thurrott.com/a-i/343596/uber-only-had-four-rides-booked-by-ai-agents-last-week)
- Colombia: [Uber in Villavicencio](https://www.uber.com/global/en/cities/villavicencio), [Noticias RCN on the 2026 expansion](https://www.noticiasrcn.com/economia/uber-en-colombia-2026-expansion-a-1-100-municipios-y-servicios-1011940), [booking for someone else (CO)](https://www.uber.com/es-CO/blog/como-pedir-uber-para-otra-persona-colombia)
