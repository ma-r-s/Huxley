# Huxley

**A voice assistant that runs at home, on a Raspberry Pi. Open it on your phone, hold the circle, talk, let go: it answers out loud.**

It tells you the weather and the news, looks things up, plays the radio and audiobooks, sets timers and reminders. You choose who it is and what it can do, and you can teach it new things in Python. It only listens while you hold the button.

[What you need](#what-you-need) · [Install it](#install-it) · [Skills](#choose-what-it-can-do) · [More phones, a watch, a walkie-talkie](#more-phones-a-watch-a-walkie-talkie) · [Cost and privacy](#cost-and-privacy) · [For developers](#for-developers)

## What you need

- **A Raspberry Pi 4 or 5** with 2 GB of memory or more, running [Raspberry Pi OS (64-bit)](https://www.raspberrypi.com/software/), connected to the internet. Any computer with Debian or Ubuntu that stays on works too.
- **An OpenAI account with some credit.** Huxley's voice is OpenAI's, and you pay them for what you use: about half a cent an answer. $5 is plenty to start.
- **A phone.** iPhone or Android: nothing to install on it.
- **A free [Tailscale](https://tailscale.com) account.** It gives your Pi the secure address your phone needs, and you can make one during the install. Your phone doesn't need Tailscale. (Already have a domain and a web server? [Skip Tailscale](./docs/self-hosting.md#your-own-https-address).)

About 15 minutes, most of it waiting.

## Install it

**1.** On the Raspberry Pi, open the **Terminal**. Or, from another computer, connect to it: on a Mac open Terminal, on Windows open PowerShell, and type `ssh pi@raspberrypi.local` (with the user name and computer name you chose when you set up the Pi). Then paste this and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/ma-r-s/Huxley/main/install.sh | bash
```

**2.** It installs everything first, then asks you for four things:

| It asks for                  | What to do                                                                                                                                                                                                                                                |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Your OpenAI key              | Add credit on [OpenAI's billing page](https://platform.openai.com/settings/organization/billing), create a key on the [keys page](https://platform.openai.com/api-keys), paste it. It is tried right away, so a wrong key or an empty account shows here. |
| Your Tailscale sign-in       | Open the link it shows, on any device, and sign in. If a second link appears, open it and press **Enable**: that turns on Funnel, which lets your phone reach the Pi from anywhere. Only people you send a personal link can use your Huxley.             |
| Your name                    | What Huxley calls you.                                                                                                                                                                                                                                    |
| The most to spend in a month | Huxley stops answering when it gets there, until the next month. Press Enter for $10.                                                                                                                                                                     |

**3.** It ends with a **QR code**. Point your phone's camera at it, open the link, allow the microphone, hold the circle and ask _"What's the weather today?"_

On the phone, **Share > Add to Home Screen** makes it look and open like an app. It works away from home too.

If something doesn't go like this, run the same command again: it continues where it stopped. Then see [when something goes wrong](./docs/self-hosting.md#when-something-goes-wrong).

## Choose what it can do

In the app, tap **Skills** at the top, then a skill, then its switch. It's ready in a few seconds. Settings, like a key, can be filled in before or after.

| Skill                                                         | What it does                                          | What it needs                                                                     |
| ------------------------------------------------------------- | ----------------------------------------------------- | --------------------------------------------------------------------------------- |
| **News**                                                      | Weather and headlines for where you are               | Nothing                                                                           |
| **Search**                                                    | Looks things up on the web                            | Nothing                                                                           |
| **Timers**                                                    | "Tell me in ten minutes"                              | Nothing                                                                           |
| **Reminders**                                                 | At a day and time, once or repeating                  | The app open, to hear them                                                        |
| **System**                                                    | The time, the volume                                  | Nothing                                                                           |
| **Radio**                                                     | Comes with seven stations                             | Nothing                                                                           |
| **Audiobooks**                                                | Reads your books, remembers where you stopped         | Book files copied to the Pi ([how](./docs/self-hosting.md#audiobooks))            |
| **Stocks**                                                    | Stock prices                                          | A [free key](https://www.alphavantage.co/support/#api-key), pasted in the app     |
| **Spotify**, **Telegram**, **WhatsApp**, **Phone**, **Rides** | Music, messages, calls, your phone's battery, an Uber | [More setup](./docs/self-hosting.md#skills-that-need-an-account), in the terminal |

The name at the top right is who you're talking to: **Chief** (quick and to the point), **Librarian** (calm, for reading and research) or **Buddy** (for kids). Tap it to change. [Make your own](./docs/self-hosting.md#your-own-persona) with one text file.

## More phones, a watch, a walkie-talkie

Each person gets their own Huxley: their own name, skills, reminders and conversations. On the Pi:

```bash
huxley-users add Ana
```

prints a message with a link to send, and a QR code. For another phone or a tablet of someone already there: `huxley-users link Ana --here`.

- **Apple Watch:** there is [an app](./clients/watchos/README.md), not in the App Store yet. You build it yourself, which needs a Mac with Xcode, and repeat it every 7 days with a free Apple account.
- **Walkie-talkie:** a [3D-printed device](./clients/firmware/README.md) with one big button, for someone who won't use a phone. It's a soldering and printing project.
- **Anything else:** whatever can open a WebSocket can be a Huxley. [The protocol](./docs/protocol.md) is one page.

## Cost and privacy

**What it costs.** Huxley is free. OpenAI charges your account for each answer, around half a cent with the default voice; when nobody talks, nothing is spent. Your monthly limit is for everyone on your Pi together. `huxley-users list` shows who spent what.

**What leaves your home.** What you say while holding the button goes to OpenAI, which answers. Web searches, weather and radio go to those services. Everything else (conversations, reminders, settings) stays on the Pi. Nobody can use your Huxley without a personal link from you.

**Update it:** run the install command again. **Remove it:** [four commands](./docs/self-hosting.md#removing-it).

## For developers

Huxley is a Python framework. A **persona** (one YAML file) says who the agent is; **skills** (Python packages) say what it can do; the runtime handles the voice session, turns, interruptions, sounds and speaking first. No skill is built into it.

```python
from huxley_sdk import SkillContext, ToolDefinition, ToolResult


class LightsSkill:
    name = "lights"
    tools = [
        ToolDefinition(
            name="set_lights",
            description="Turn the lights on or off.",
            parameters={
                "type": "object",
                "properties": {"on": {"type": "boolean"}},
                "required": ["on"],
            },
        )
    ]

    async def setup(self, ctx: SkillContext) -> None: ...

    async def handle(self, tool_name: str, args: dict) -> ToolResult:
        return ToolResult(output="Lights on." if args["on"] else "Lights off.")

    async def teardown(self) -> None: ...
```

- **[Run it on your laptop](./docs/development.md)**, change it, run the tests
- **[Write a skill](./docs/skills/authoring.md)**, start to finish
- **[Write a persona](./docs/personas/README.md)**
- **[How it works](./docs/architecture.md)**, and [all the docs](./docs/README.md) (also at [huxley.ma-r-s.com/docs](https://huxley.ma-r-s.com/docs))

Huxley began as a voice assistant for one elderly blind man.

---

MIT License
