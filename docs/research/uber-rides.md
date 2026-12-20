# Uber rides from Huxley: research

**Date**: 2026-12-19 · **Probe**: [`scripts/uber_probe.py`](../../scripts/uber_probe.py) · **Question**: how hard is it for Huxley to book Ubers for its user (Mario's own use first)? · **Design**: [`docs/rides.md`](../rides.md)

## TL;DR

- **Booking Ubers is partner-only, and has been since 2019.** Uber gave API developers 7 days' notice and cut public API access on 2019-06-13; only "existing partnerships" kept it. Today every page and the dashboard say the same thing: contact an Uber business development representative.
- **Tested on Mario's account (2026-12-19)**: a new app gets no scopes at all, for either grant type. The scopes page's "works on your own account without review" rule is dead text. An individual developer can't book a ride through Uber's API.
- **Even big companies mostly don't get booking.** Amazon (Alexa+) books end to end. OpenAI's Uber app in ChatGPT does not: you set the trip up in ChatGPT and finish it in the Uber app. Uber's own MCP server quotes fares only; booking is "coming soon". Google's Gemini books by operating the Uber app's screen, not through an API.
- **Agents booking Uber is barely a thing.** On the Q3 2026 earnings call Uber's CFO said agents booked 4 rides in Halloween week, against about 320 million trips.
- **The routes that work without Uber's yes**: a prefilled deep link a person confirms (half a day), or driving Uber's own app or web page the way Gemini and Rabbit do (days, fragile, against Uber's terms).

## How hard is access, really

| Who                                                       | Books Ubers? | How                                                                                   |
| --------------------------------------------------------- | ------------ | ------------------------------------------------------------------------------------- |
| An individual developer (Mario, tested)                   | No           | New app gets no scopes; "contact business development"                                |
| Developers in 2015 to 2019                                | Yes          | Public Riders API; privileged `request` scope worked on your own account              |
| OpenAI (ChatGPT app, US)                                  | **No**       | Shows options; ride request and payment happen in the Uber app                        |
| Uber's own Rides MCP (Claude, ChatGPT connectors)         | **Not yet**  | Fare estimates only; booking "coming soon"; allowlisted developer preview, US listing |
| Amazon (Alexa+, US)                                       | Yes          | Partner integration: link your Uber account, Alexa books on your default card         |
| Google (Gemini on Android, US/Korea, beta since Feb 2026) | Yes          | Operates the Uber app's screen in a virtual window, asks before paying                |
| Uber itself                                               | Yes          | Voice booking inside the Uber app (US beta since April 2026, OpenAI Realtime)         |

So asking for booking access as one person is asking for something OpenAI doesn't have. It isn't pretending: it was open until 2019, and Uber's own docs still describe it. It just isn't granted any more outside partnerships.

## Who has shipped "order me an Uber"

- **2015 to 2019, the open API**: Google Maps (book from the transit options), Alexa's first Uber skill (2016), Google Assistant, Facebook Messenger, Slack and many travel and calendar apps. Most died with the 2019 cutoff or became partner deals.
- **Siri (2016)**: SiriKit ride booking let "Hey Siri, get me an Uber" book without opening the app. Apple dropped Siri support for ride-booking intents in iOS 15 (2021); Maps and Shortcuts kept the intent, if the app still ships it.
- **Rabbit R1 (2024)**: drove Uber's web app in the cloud. Reviews found it slow, often failing, and limited to a handful of services.
- **Alexa+ (2025)**: books Ubers by voice end to end, US, Prime.
- **Gemini on Android (2026)**: books by tapping through the Uber app for you; Galaxy S26 and Pixel 10, US and Korea.
- **ChatGPT (2025)**: Uber's app sets the trip up, you confirm in the Uber app. Lyft's ChatGPT app is reported to book inside the chat (US; Lyft's page wouldn't load to confirm).
- **Community MCP servers**: several automate Uber's website for Claude or ChatGPT; unofficial.

Every polished one is US-only. From Colombia, none of them book.

## The routes for Huxley

| Route                          | Books a ride?                                                                | Needs                                              | Effort                            | Verdict                             |
| ------------------------------ | ---------------------------------------------------------------------------- | -------------------------------------------------- | --------------------------------- | ----------------------------------- |
| Riders API on your own account | Yes                                                                          | Uber's approval; a new app gets no scopes (tested) | 4-5 days once granted             | **Closed**                          |
| Guest Rides API (Uber Central) | Yes, for someone with no app                                                 | Uber for Business + Uber's allowlist               | 4-5 days + business account       | Partner-only                        |
| Uber Rides MCP                 | **Not yet**: estimates only                                                  | Uber's allowlist (`3p.rides.mcp`)                  | Hours, once it books and opens up | Watch it                            |
| Deep link                      | Through you: Huxley prefills pickup and destination, you tap Confirm in Uber | Nothing                                            | Half a day                        | Works today, saves little           |
| Driving Uber's app or website  | Yes, until it breaks                                                         | Your logged-in session; against Uber's terms       | Days, then upkeep                 | Only if you accept the account risk |

Uber also runs a newer partner platform (third-party rides demand, with its own booking API and the MCP server on top). Onboarding goes through an Uber contact and its pages are marked confidential.

## Riders API, in detail (for the day it opens)

- **Endpoints**: `GET /products`, `POST /requests/estimate` (fare with a `fare_id`, plus pickup ETA), `POST /requests`, `GET /requests/{id}` (status, driver, vehicle, location), `DELETE /requests/{id}` (cancel), `GET /requests/{id}/receipt`.
- **Auth**: OAuth authorization code at `auth.uber.com/oauth/v2/authorize`; 30-day tokens with a refresh token. Server tokens are no longer issued.
- **Sandbox**: `sandbox-api.uber.com`, simulated trips you push through states by API.
- **Limits**: `POST /requests` is 100 an hour; one active ride per account. Rides are for the signed-in account; there is no "ride for someone else" field.

## What a skill would need (if Uber ever says yes)

1. **Sign-in once**: OAuth, the token in `ctx.secrets`, refreshed before 30 days.
2. **Places by name**: "home", "office" with coordinates in config; spoken addresses through a geocoder are where wrong pins come from.
3. **Quote, say it, then book**: price and wait in one sentence; book only after a spoken yes, with the quote's `fare_id`.
4. **A trip watcher**: poll the trip every 15 to 30 s and speak up when a car is assigned (colour, make, plate, minutes), arriving, cancelled or nobody accepted.
5. **Cancel**: say the fee first.
6. **Every failure out loud**: no cars, payment declined, sign-in expired.

## Probe results

**2026-12-19, developer.uber.com with Mario's account (Chrome):**

- Create Application has four steps: API suite, organization, application, next instructions. The 24 suites are partner products (Eats Marketplace, Uber Pay, Family, Financial Services, 3PL Consumer APIs, ...); there is no Riders suite. "Others" is the one to pick "if no other API Suite is valid". The old create page returns 404.
- An app needs an organization: name, postal address, email. Created "Huxley" and a test app under "Others".
- **Authorization Code**: "Your application currently does not have access to Authorization Code scopes", contact "your Uber business development representative". **Client Credentials**: the same. **Agreements**: none to sign, so nothing unlocks even the sandbox.
- Uber's stated path: sandbox, finish the integration, request verification (a queue of variable length), then a production app. With no scopes, it can't start.

`scripts/uber_probe.py` can't run until Uber grants `profile request`.

**Web booking, same day, Mario's Chrome**: m.uber.com books from Colombia with the account's saved card. A quote between two public places in Villavicencio listed Prioridad, Economy, Moto and Espera y Ahorra with prices in COP and pickup times, then a single "Pedir" button (not pressed). The page state lives in the URL (`m.uber.com/go/product-selection?pickup=...&drop[0]=...&vehicle=...`), so a prefilled web link leaves one tap, and a browser driving it would be one click from booking. The "Para mí" menu also books for someone else.

## Sources

- Uber Riders API: [introduction (approval banner)](https://developer.uber.com/docs/riders/introduction), [change log](https://developer.uber.com/docs/riders/change-log), [scopes](https://developer.uber.com/docs/riders/guides/scopes), [API reference](https://developer.uber.com/docs/riders/references/api), [ride request tutorial](https://developer.uber.com/docs/riders/ride-requests/tutorials/api/curl)
- 2019 cutoff: [Hacker News, 2019-06-06](https://news.ycombinator.com/item?id=20118266), [UberPeople forum](https://www.uberpeople.net/threads/the-end-of-surge-chaser-and-other-3rd-party-applications.334859/)
- Guest Rides: [introduction](https://developer.uber.com/docs/guest-rides/introduction), [build guide](https://developer.uber.com/docs/guest-rides/guest-ride-api-build-guide/overview)
- Uber Rides MCP: [introduction](https://developer.uber.com/docs/third-party-rides-demand-mcp/introduction), [getting started](https://developer.uber.com/docs/third-party-rides-demand-mcp/getting-started), [directory listing review](https://agentman.ai/agentskills/connections/mcp-server/uber)
- ChatGPT: [TechCrunch on ChatGPT apps](https://techcrunch.com/2025/10/24/how-to-use-the-new-chatgpt-app-integrations-including-spotify-figma-canva-and-others), [Lyft in ChatGPT](https://www.lyft.com/rider/ai-assistants/chatgpt)
- Alexa+: [Amazon help: booking rides](https://www.amazon.com/gp/help/customer/display.html?nodeId=TiGWUi7DKWhq65i6zg), [Skift, 2025-02](https://skift.com/2025/02/26/amazon-alexas-ai-upgrade-book-uber-rides-and-plan-travel/)
- Gemini: [TechBuzz, 2026-02-25](https://www.techbuzz.ai/articles/gemini-now-books-ubers-and-orders-food-on-galaxy-s26)
- Uber voice booking: [OpenAI customer story](https://openai.com/index/uber), [The Next Web, 2026-04-30](https://thenextweb.com/news/uber-expands-to-hotel-bookings-new-app-feature)
- Siri: [Apple, deprecated SiriKit intent domains](https://developer.apple.com/support/deprecated-sirikit-intent-domains)
- Rabbit R1: [TechCrunch, 2024-09-23](https://techcrunch.com/2024/09/23/rabbits-web-based-large-action-model-agent-arrives-on-r1-as-early-as-this-week)
- Deep links: [introduction](https://developer.uber.com/docs/deep-linking)
- Usage: [Thurrott, 2026-11-06](https://www.thurrott.com/a-i/343596/uber-only-had-four-rides-booked-by-ai-agents-last-week)
