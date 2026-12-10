"""The few pages the front serves itself; the app is everything else."""

from __future__ import annotations

from html import escape

_STYLE = """
:root { color-scheme: light dark; }
body { font: 17px/1.5 -apple-system, system-ui, sans-serif; margin: 0;
  min-height: 100vh; display: flex; align-items: center; justify-content: center;
  background: #0f1115; color: #e9e9ee; }
main { max-width: 32rem; padding: 2rem 1.5rem; }
h1 { font-size: 1.6rem; margin: 0 0 .75rem; }
h2 { font-size: 1.1rem; margin: 1.5rem 0 .25rem; }
p, li { color: #c4c6cf; }
a { color: #8fb4ff; }
button { font: inherit; font-weight: 600; padding: .8rem 1.6rem; border: 0;
  border-radius: 999px; background: #e9e9ee; color: #0f1115; margin-top: 1rem; }
button:disabled { opacity: .5; }
label { display: block; margin-top: 1rem; color: #c4c6cf; }
input { font: inherit; width: 100%; box-sizing: border-box; margin-top: .35rem;
  padding: .7rem .9rem; border-radius: .7rem; border: 1px solid #3a3d47;
  background: #1a1d24; color: #e9e9ee; }
.note { font-size: .9rem; color: #9a9caa; }
.error { color: #ff9b9b; }
"""


def _page(title: str, body: str, *, head: str = "") -> str:
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        '<meta name=robots content="noindex">'
        f"<title>{escape(title)}</title>{head}<style>{_STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )


# Fills the phone's timezone into the form and stops a second tap. The
# tap itself is still the person's: nothing here submits the form.
_JOIN_SCRIPT = (
    "<script>"
    "try{document.getElementById('tz').value="
    "Intl.DateTimeFormat().resolvedOptions().timeZone||''}catch(e){}"
    "document.querySelector('form').addEventListener('submit',function(){"
    "var b=document.querySelector('button');setTimeout(function(){b.disabled=true},0)})"
    "</script>"
)


def join_page(
    token: str,
    *,
    name: str,
    joining: bool,
    signed_in_as: str | None = None,
    error: str | None = None,
) -> str:
    """One tap signs in, with a POST: link previews and mail scanners
    (which GET, and some run scripts) never spend a use of the link.

    `joining`: they haven't joined yet, so the page asks what Huxley
    should call them (prefilled with `name`, the hint the invite came with).
    """
    action = f"/join/{escape(token)}"
    head = (
        '<meta property="og:title" content="Your invite to try Huxley">'
        '<meta property="og:description" content="A voice assistant you talk to like a walkie-talkie.">'
    )
    switch = (
        f"<p class=note>This phone is signed in as {escape(signed_in_as)}. "
        "Starting signs it in with this invite instead.</p>"
        if signed_in_as
        else ""
    )
    problem = f'<p class="error">{escape(error)}</p>' if error else ""
    if joining:
        body = (
            "<h1>Welcome to Huxley</h1>"
            "<p>A voice assistant you talk to like a walkie-talkie.</p>"
            f'<form method=post action="{action}">'
            "<label for=name>What should Huxley call you?</label>"
            f'<input id=name name=name value="{escape(name)}" maxlength=40 required '
            'autocomplete="given-name" autocapitalize=words enterkeyhint=go>'
            f"{problem}"
            "<input type=hidden id=tz name=tz>"
            f"{switch}"
            "<button type=submit>Start</button></form>"
            "<p class=note>You can change your name later in the app.</p>"
        )
    else:
        body = (
            f"<h1>Hi {escape(name)}</h1>"
            "<p>Your invite to try Huxley, a voice assistant you talk to like a walkie-talkie.</p>"
            f'<form method=post action="{action}">'
            "<input type=hidden id=tz name=tz>"
            f"{switch}"
            "<button type=submit>Start</button></form>"
        )
    return _page("Huxley", body + _JOIN_SCRIPT, head=head)


_REASONS = {
    "unknown": "This link isn't valid.",
    "expired": "This link has expired.",
    "used_up": "This link has already been used.",
    "revoked": "This invite has ended.",
    "ended": "This invite has ended. Thanks for trying Huxley!",
}


def join_refused_page(reason: str, owner: str) -> str:
    text = _REASONS.get(reason, "This link can't be used.")
    body = (
        f"<h1>Huxley</h1><p>{escape(text)}</p><p>Ask {escape(owner)} for a new personal link.</p>"
    )
    return _page("Huxley", body)


def no_app_page() -> str:
    return _page("Huxley", "<h1>Huxley</h1><p>The app isn't built on this server yet.</p>")


def privacy_page(owner: str) -> str:
    o = escape(owner)
    body = f"""
<h1>Privacy</h1>
<p>Huxley is a personal project of {o}'s, open to a few invited people.
This is everything that happens to what you say.</p>
<h2>Your voice</h2>
<p>While you hold the button, your voice goes to {o}'s server and on to
OpenAI's Realtime API, which hears it and answers. Under OpenAI's API
terms it isn't used to train their models. Nothing is recorded as audio.</p>
<h2>Your conversations</h2>
<p>Your Huxley keeps the text of your conversations so it can remember
them and you can look back; you can delete any of them in the app.
The server's logs (they include that text) are deleted after 30 days.
Your timers and reminders stay until they're done.
Huxley knows the name you gave it and uses it when it talks to you.</p>
<h2>Who sees it</h2>
<p>{o}, to fix what breaks. Nothing is sold or shared with anyone else.
Web search goes out to search engines; the news and weather to
Google News and Open-Meteo.</p>
<h2>Deleting it</h2>
<p>Ask {o} and everything of yours is deleted: your conversations,
timers, reminders and logs.</p>
<p><a href="/">Back to Huxley</a></p>
"""
    return _page("Huxley: privacy", body)
