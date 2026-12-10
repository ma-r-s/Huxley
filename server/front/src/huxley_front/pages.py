"""The few pages the front serves itself; the app is everything else."""

from __future__ import annotations

from html import escape

from huxley_front import design

_CSS = """
.join .ring { margin-bottom: 6px; }
.join form { display: flex; flex-direction: column; gap: 18px; margin-top: 6px; }
.prose h2 { font-family: var(--hux-serif); font-weight: 400; font-size: 26px; line-height: 1.1;
  margin: 14px 0 -8px; }
.prose p:not(.lede) { font-size: 15px; line-height: 1.6; }
"""


def _top() -> str:
    return "<div class=top><span class=wordmark>huxley</span></div>"


def _page(title: str, body: str, *, head: str = "", main_class: str = "") -> str:
    return design.page(title, body, head=head, css=_CSS, main_class=main_class)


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
        f"<p class=tip>This phone is signed in as {escape(signed_in_as)}. "
        "Starting signs it in with this invite instead.</p>"
        if signed_in_as
        else ""
    )
    problem = f"<p class=error role=alert>{escape(error)}</p>" if error else ""
    if joining:
        body = (
            "<div class=ring aria-hidden=true></div>"
            "<h1 class=title>Welcome to Huxley</h1>"
            "<p class=lede>A voice assistant you talk to like a walkie-talkie.</p>"
            f'<form method=post action="{action}">'
            "<div class=field><label for=name class=eyebrow>What should Huxley call you?</label>"
            f'<input id=name name=name value="{escape(name)}" maxlength=40 required '
            'autocomplete="given-name" autocapitalize=words enterkeyhint=go></div>'
            f"{problem}"
            "<input type=hidden id=tz name=tz>"
            f"{switch}"
            "<button type=submit class=btn>Start</button></form>"
            "<p class='dim small'>You can change your name later in the app.</p>"
        )
    else:
        body = (
            "<div class=ring aria-hidden=true></div>"
            f"<h1 class=title>Hi {escape(name)}</h1>"
            "<p class=lede>Your invite to try Huxley, a voice assistant you talk to like a walkie-talkie.</p>"
            f'<form method=post action="{action}">'
            "<input type=hidden id=tz name=tz>"
            f"{switch}"
            "<button type=submit class=btn>Start</button></form>"
        )
    return _page("Huxley", body + _JOIN_SCRIPT, head=head, main_class="center join")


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
        "<div class=ring aria-hidden=true></div>"
        f"<h1 class=title>{escape(text)}</h1>"
        f"<p class=lede>Ask {escape(owner)} for a new personal link.</p>"
    )
    return _page("Huxley", body, main_class="center join")


def no_app_page() -> str:
    body = "<h1 class=title>Huxley</h1><p class=lede>The app isn't built on this server yet.</p>"
    return _page("Huxley", body, main_class="center")


def privacy_page(owner: str) -> str:
    o = escape(owner)
    body = f"""
<h1 class=title>Privacy</h1>
<p class=lede>Huxley is a personal project of {o}'s, open to a few invited people.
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
<p><a class="btn ghost" href="/">Back to Huxley</a></p>
"""
    return _page("Huxley: privacy", _top() + body, main_class="prose")
