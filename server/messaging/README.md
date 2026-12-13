# huxley-messaging

What `huxley-skill-telegram` and `huxley-skill-whatsapp` both need, in one
place. Not a skill: it has no entry point and nothing to configure.

- `contacts`: the persona's `contacts.json`, a contact found by its spoken
  name, a phone number completed, checked and read out digit by digit, and
  when a message came in the user's words.
- `inbox`: `InboxBuffer`, one sender's burst of messages as one announcement.

```bash
uv run --package huxley-messaging pytest server/messaging/tests
```
