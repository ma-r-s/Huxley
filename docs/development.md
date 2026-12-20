# Running Huxley on your laptop

For changing Huxley or writing a skill. To use it every day, [install it on a Raspberry Pi](../README.md#install-it) instead.

macOS or Linux. Windows is untested (WSL should work).

## Before you start

- git, [uv](https://docs.astral.sh/uv/) (it brings Python 3.13) and [bun](https://bun.sh)
- `ffmpeg`, for radio and audiobooks: `brew install ffmpeg` or `sudo apt install ffmpeg`
- On Linux, a C compiler and the Python headers: `sudo apt install unzip build-essential python3-dev` (one of Telegram's parts is compiled; bun's installer needs `unzip`)
- An [OpenAI key](https://platform.openai.com/api-keys), on an account with credit

## Run it

Once:

```bash
git clone --depth 1 https://github.com/ma-r-s/Huxley.git && cd Huxley
```

```bash
uv sync --all-packages --frozen
```

```bash
(cd clients/pwa && bun install --frozen-lockfile)
```

Put your key in `server/runtime/.env`, with the persona to run (`basic`, `chief`, `librarian`, `buddy`, or `abuelos`, which speaks Spanish; without this line you get `abuelos`):

```
HUXLEY_OPENAI_API_KEY=sk-...
HUXLEY_PERSONA=basic
```

Then two terminals. The server:

```bash
cd server/runtime && uv run huxley
```

It's ready when it logs `huxley_ready`. If it logs `connection_failed` with `problem=key` or `problem=credit`, OpenAI refused the key or the account has no credit; `problem=config` means it refused a setting, a tool or the model, and `session.config_rejected` just before says which.

And the app:

```bash
cd clients/pwa && bun dev
```

Open [http://localhost:5174](http://localhost:5174), hold the circle or the space bar, talk.

The browser gives the page a microphone on `localhost` and on https, nowhere else: `http://192.168...` from your phone won't work. [Installing it](../README.md#install-it) is the way to use a phone; on a Mac, `tailscale serve` in front of port 5174 also does.

## Change something

- **A persona** is `server/personas/<name>/persona.yaml`. Restart the server after an edit. To make one, copy `basic` and see [personas/README.md](./personas/README.md).
- **A skill** of your own: [skills/authoring.md](./skills/authoring.md). The twelve in `server/skills/` are already installed; the Skills screen in the app turns them on and off.
- **The walkie**: [clients/firmware/README.md](../clients/firmware/README.md). **The watch app**: [clients/watchos/README.md](../clients/watchos/README.md).

## Before you send a change

```bash
uv run ruff check server/ && uv run mypy server/sdk/src server/runtime/src server/front/src
```

```bash
uv run --package huxley pytest server/runtime/tests
```

```bash
cd clients/pwa && bun run check
```

Each package's tests run with `--package`; [CLAUDE.md](../CLAUDE.md#commands) has every command. A fuller check of a fresh checkout is [verifying.md](./verifying.md).
