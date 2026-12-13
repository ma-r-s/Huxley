# huxley-skill-whatsapp

WhatsApp for Huxley: send and read messages, play voice notes aloud, and hear
who wrote, through a small local service that holds the account.

What the user hears, the config, the token file and the service's contract are
in [`docs/skills/whatsapp.md`](../../../docs/skills/whatsapp.md).

```bash
uv run --package huxley-skill-whatsapp pytest server/skills/whatsapp/tests
```
