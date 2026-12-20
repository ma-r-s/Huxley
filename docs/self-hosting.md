# Huxley at home: the guide

For someone with a Raspberry Pi and a phone. Installing is in the [README](../README.md#install-it); this page is everything after: adding people, skills that need an account, what to do when something goes wrong, and how it's built.

## Everyday commands

On the Pi, in the terminal:

```
huxley-users add Ana              someone new: a message with a link to send them, and a QR code
huxley-users link Ana --here      another phone of someone already there, next to you
huxley-users list                 who uses it, when they last did, what it cost
huxley-users set Ana --daily 1    the most Ana can use a day, in dollars
huxley-users revoke Ana           signs Ana out everywhere and stops their Huxley (`restore` undoes it)
huxley-users wipe Ana --yes       deletes Ana and everything of theirs, for good
huxley-users key                  a new OpenAI key
huxley-users key --check          is the saved key working?
```

A name works if only one person has it; otherwise use the id that `list` shows.

**The monthly limit** is `monthly_all_usd` in `~/.config/huxley-front/front.toml`, for everyone together. After changing that file: `systemctl --user restart huxley-front`.

**Updating** is the install command again. It keeps everyone's settings, skills and conversations, and waits until nobody is talking.

## Skills that need an account

Most skills turn on with a tap in the app. These need more:

- **Audiobooks.** [Below](#audiobooks).
- **Stocks.** Get a free key from [Alpha Vantage](https://www.alphavantage.co/support/#api-key). In the app, Skills > Stocks: paste it, add your stocks, press **Save**.
- **Rides.** Orders an Uber. It runs a browser on the Pi (about 500 MB while in use; the installer sets it up) and needs your Uber sign-in, done once on a computer with a screen (Uber stops a browser with none). Turn Rides on in the app, then on the computer you installed from, with your Pi's address and your name in `huxley-users list`:

  ```bash
  uv run https://raw.githubusercontent.com/ma-r-s/Huxley/main/scripts/rides_login.py pi@raspberrypi.local ana
  ```

  A Chrome window opens on Uber: sign in yourself. It sends only Uber's session to the Pi over ssh and leaves nothing on the computer. Run it again if Huxley ever says Uber signed it out. [The guide](./skills/rides.md#config).
- **Spotify.** Needs Premium, a Spotify developer account and Docker on the Pi. [The guide](./skills/spotify.md#setup). Allow an hour.
- **Telegram.** Needs a second phone number for Huxley to sign in with. [The guide](./skills/telegram.md#persona-config).
- **WhatsApp.** Needs a separate program that speaks to WhatsApp, which Huxley doesn't install. [What it has to do](./skills/whatsapp.md#the-service).
- **Phone.** Reminds someone to charge their Android phone. Needs [an app](../clients/hotspot-keeper/README.md) you build and install on it yourself.

### Audiobooks

Each book is **one audio file** (`.m4b` is best; `.mp3`, `.m4a`, `.ogg`, `.opus`, `.flac` and `.wav` work too), in a folder named after its author, inside `~/huxley-books` on the Pi:

```
huxley-books/
  Jane Austen/
    Pride and Prejudice.m4b
  Mark Twain/
    Tom Sawyer.mp3
```

The file's name is the title Huxley knows it by. A book that came as many MP3 files plays as that many books: join them into one first (for example with [m4b-tool](https://github.com/sandreas/m4b-tool)). Free books: [LibriVox](https://librivox.org/).

To copy them from a Mac (Terminal) or Windows (PowerShell): first go to the folder that holds the author folders (type `cd `, a space, then drag that folder into the window and press Enter), then, with the Pi's user and name:

```bash
scp -r "Jane Austen" pi@raspberrypi.local:huxley-books/
```

From a USB stick plugged into the Pi, in its Terminal (the stick's name is under `/media/`):

```bash
cp -r /media/$USER/*/"Jane Austen" ~/huxley-books/
```

To check, on the Pi:

```bash
ls -R ~/huxley-books
```

Each audio file under an author's folder is one book. Then in the app, turn Audiobooks off and on again, and ask Huxley _"What books do you have?"_

### Following the developers' guides

The Spotify, Telegram and WhatsApp guides were written for developers. Two things to know when following them here:

- Where they say to edit `persona.yaml`, edit **`~/huxley-people/<id>/person.yaml`** instead, or the next update undoes it. What you'd write under `skills:` goes under `overlay:`, then the persona's name:

  ```yaml
  overlay:
    chief:
      skills:
        telegram:
          contacts: { ana: "+34600000000" }
  ```

  Then `huxley-users render <id> --restart`.

- Where they say `<persona>/data/`, it's `~/huxley-people/<id>/personas/chief/data/` (or `librarian`, `buddy`).

## Skills you wrote, or someone else did

A skill is a Python package ([how to write one](./skills/authoring.md)). Put each on its own line in `~/.config/huxley-front/skills.txt`, as a folder's full path, a PyPI name or a git address:

```
/home/pi/my-lights-skill
huxley-skill-example
git+https://github.com/someone/huxley-skill-other.git
```

Run the install command again. They show up in the app under Skills, to turn on like the others, and every update keeps them. A skill runs with all of your user's permissions on the Pi: only add ones you trust.

## Your own persona

A persona is who you talk to: its name, voice, languages, instructions and starting skills, in one text file.

1. Copy one: `cp -r ~/huxley/server/personas/chief ~/huxley/server/personas/ada`, and edit `persona.yaml` in the copy ([every field](./personas/README.md#fields)). Updates leave your copy alone.
2. Offer it in the app: at the **end** of `~/.config/huxley-front/front.toml`, list every persona people can choose. `chief` has to stay in the list unless you change `default_persona`.

   ```toml
   [[personas]]
   name = "chief"
   label = "Chief"
   blurb = "Quick and to the point."

   [[personas]]
   name = "ada"
   label = "Ada"
   blurb = "Mine."
   ```

3. `systemctl --user restart huxley-front`, then `huxley-users render --restart`.

## When something goes wrong

Running the install command again is always safe, and fixes most half-done installs.

| What you see                                         | What it is                                                    | What to do                                                                                                                              |
| ---------------------------------------------------- | ------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| The installer stops with red text                    | It says which step; the details are in `~/huxley-install.log` | Do what it says, run the command again                                                                                                  |
| _"OpenAI doesn't know this key"_                     | The key was copied wrong or deleted                           | Make a new one on [the keys page](https://platform.openai.com/api-keys), `huxley-users key`                                             |
| _"the account has no credit"_, or the app says so    | OpenAI is prepaid                                             | [Add credit](https://platform.openai.com/settings/organization/billing), wait a minute, `huxley-users key --check`                      |
| The phone can't open the link                        | A new address can take 10 minutes to work everywhere          | Wait. Then `sudo tailscale funnel status` should show the address and `127.0.0.1:8790`                                                  |
| The app says _"No microphone on this address"_       | The page was opened without https                             | Open the personal link, the one starting with `https://`                                                                                |
| The app says _"Mic access denied"_                   | The phone's browser was told no                               | iPhone: tap **aA** in Safari's address bar > Website Settings > Microphone > Allow. Android: the icon left of the address > Permissions |
| _"Huxley reached its spending limit for this month"_ | The monthly limit                                             | It comes back on the 1st, or raise it (above)                                                                                           |
| It takes a while to answer, or cuts out              | The Pi or its Wi-Fi is struggling                             | A network cable on the Pi helps most                                                                                                    |
| It hears you but doesn't remind you                  | Reminders are spoken by the open app                          | Keep the app open on the phone or tablet that should say it                                                                             |

Still stuck? Ask Huxley what's wrong with someone's Huxley, then what it has been doing:

```bash
huxley-users show <id>
```

```bash
huxley-users logs <id>
```

The part every phone goes through first:

```bash
journalctl --user -u huxley-front -n 50 -o cat
```

If that says _"insufficient permissions"_ (your user isn't in the `adm` group, as the Pi's first user is):

```bash
sudo journalctl _SYSTEMD_USER_UNIT=huxley-front.service -n 50 -o cat
```

and [open an issue](https://github.com/ma-r-s/Huxley/issues) with what you find. None of them shows your key or a link; they do show names.

## Removing it

```bash
huxley-users list   # for each person there: huxley-users wipe <id> --yes
```

If you used Tailscale:

```bash
sudo tailscale funnel reset
```

```bash
systemctl --user disable --now huxley-front
```

```bash
rm -rf ~/huxley ~/huxley-people ~/.config/huxley-front ~/.local/share/huxley-front ~/.config/systemd/user/huxley-*; sudo rm -f /usr/local/bin/huxley-users
```

Your books in `~/huxley-books` stay. Delete the key at OpenAI too.

## Your own https address

Tailscale is the easy way. If you have a domain of your own, you can use it instead: send `https://huxley.example.com` (your name for it) to `http://127.0.0.1:8790` on the Pi, WebSockets included, then install with the address:

```bash
curl -fsSL https://raw.githubusercontent.com/ma-r-s/Huxley/main/install.sh | HUXLEY_ADDRESS=https://huxley.example.com bash
```

The same command with a new address moves an existing install. Send only port 8790 out, never a person's own port.

**With Caddy**, when your router can forward ports 80 and 443 to the Pi and the domain points at your home's address. Caddy gets the certificate and passes WebSockets through by itself:

```bash
sudo apt update && sudo apt install -y caddy
```

```bash
printf 'huxley.example.com {\n\treverse_proxy 127.0.0.1:8790\n}\n' | sudo tee /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

**With a Cloudflare tunnel**, when the domain is on Cloudflare: no router changes. [Install cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/), then:

```bash
cloudflared tunnel login && cloudflared tunnel create huxley && cloudflared tunnel route dns huxley huxley.example.com
```

and in `~/.cloudflared/config.yml` (the credentials file is the one `create` printed):

```yaml
tunnel: huxley
credentials-file: /home/pi/.cloudflared/<the id it printed>.json
ingress:
  - hostname: huxley.example.com
    service: http://127.0.0.1:8790
  - service: http_status:404
```

```bash
sudo cloudflared --config ~/.cloudflared/config.yml service install
```

## What it puts where

|                                   |                                                                                                         |
| --------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `~/huxley`                        | The code. Don't edit it: an update stops if you did                                                     |
| `~/huxley-people/<id>`            | One person: settings (`person.yaml`), conversations, reminders, skills' keys, logs. Back this up        |
| `~/huxley-books`                  | Audiobooks, shared by everyone                                                                          |
| `~/.config/huxley-front`          | `front.toml` (settings), `openai.env` (your key, readable only by you), `skills.txt` (skills you added) |
| `~/.local/share/huxley-front`     | Who has access, what it cost. Back this up too                                                          |
| `~/.config/systemd/user/huxley-*` | The services that start it with the computer                                                            |

Plus uv, bun, Tailscale (unless you gave your own address) and some system packages (the list is `PACKAGES` in [install.sh](../install.sh)), and the command `huxley-users`.

## How it's built

- **The same thing Mario runs.** The install is [huxley-front](./multi-user.md) with one person in it. No separate single-user mode: a household is more rows. Its security is [described there](./multi-user.md#is-it-secure): personal links, one sign-in per device, each person's Huxley reachable only through the front.
- **People on a home box can change their skills** (`new_people = "home"` in `front.toml`, which sets `manage_skills`). They can't install packages or restart anything from the app.
- **Tailscale Funnel gives the address**, because browsers give a page the microphone only over https. It's free, works away from home, and the phone needs nothing. Against: it's in beta, with bandwidth limits Tailscale doesn't state. Rejected as the default: Tailscale Serve (needs the app on every phone), a Cloudflare tunnel (needs a domain), a local certificate (trusted by hand on each phone).
- **Only the front is public** (port 8790). Never forward a person's port, and never set `connect_secret: false` or `lan: true` in their file.
- **The installer is the updater**, and safe to run at any point. It tries the OpenAI key with a real answer, since a lighter check passes on an account with no credit. It installs every skill and builds the web app on the Pi: nothing to publish with each version, and no skill is ever missing. That includes the headless browser rides use (Playwright's Chromium, and the system parts Playwright lists as missing, so the password is asked only when one is); a failure there is said and the rest goes on.
- **Monitoring isn't included.** `server/watch` is Mario's own tool and will move out (T1.69). What Huxley offers is structured logs, `/health` and `huxley-users show --json`.

**Tested** on a clean Debian 13 (arm64) virtual machine, from the one command to a person using the app, through updates and restarts. **Not yet tested:** a physical Raspberry Pi, and Tailscale's part from start to end with a phone on cellular.
