# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.49"]
# ///
"""Sign in to Uber for Huxley's rides skill, from any computer with a
screen, and send the session to your Huxley over ssh (T1.77,
docs/skills/rides.md).

    uv run https://raw.githubusercontent.com/ma-r-s/Huxley/main/scripts/rides_login.py pi@raspberrypi.local ana

The first argument is how you reach the Huxley machine with ssh (as when
you installed it), the second the person whose rides it is (`huxley-users
list` there). A Chrome window opens on Uber: sign in yourself, with your
number or email and the code Uber sends. This script never sees what you
type. When you're in, it keeps only Uber's own cookies, closes the window,
deletes its profile, and pipes the session to `huxley-users secret set` on
the Huxley machine (ssh may ask for that machine's password). Nothing is
left on this computer.

Why a computer: on the Huxley machine the browser has no screen, and Uber's
sign-in page answers such a browser with a bot check. Huxley doesn't get
around checks, so the sign-in happens here, in a real window.

Browser: Chrome if installed, else Edge, else Playwright's own Chromium
(downloaded once, about 150 MB).
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Playwright

START = "https://m.uber.com/go/home"
WAIT_S = 30 * 60  # a sign-in with a code by text message, done slowly
LOCALE = "en-US"  # the page's words, whatever this computer's language
SIGNED_IN = 'button[aria-label="Open profile menu"]'
# Uber sets this on .uber.com at sign-in; a signed-out visit has none
# (checked 2026-12-20), whatever language the page is in.
SESSION_COOKIE = "sid"


def only_uber(state: dict[str, Any]) -> dict[str, Any]:
    """The storage state with Uber's cookies and origins only: signing in
    with Google or Apple leaves their sessions in the same browser, and
    those never go to the Huxley machine."""

    def uber(host: str) -> bool:
        host = host.lstrip(".").lower()
        return host == "uber.com" or host.endswith(".uber.com")

    cookies = [c for c in state.get("cookies", []) if uber(str(c.get("domain", "")))]
    origins = [
        o
        for o in state.get("origins", [])
        if uber(str(o.get("origin", "")).split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0])
    ]
    return {"cookies": cookies, "origins": origins}


def has_session(cookies: list[dict[str, Any]]) -> bool:
    return any(
        c.get("name") == SESSION_COOKIE and str(c.get("domain", "")).lstrip(".") == "uber.com"
        for c in cookies
    )


def _signed_in(context: BrowserContext, pages: list[Page]) -> bool:
    """Back on Uber's ride page with a session: by its cookie, or the
    profile button (the page in English)."""
    from playwright.sync_api import Error

    try:
        back = [p for p in pages if p.url.startswith("https://m.uber.com/")]
        if not back:
            return False
        return has_session(context.cookies()) or any(p.locator(SIGNED_IN).count() for p in back)
    except Error:  # mid-navigation: ask again on the next tick
        return False


def _open(pw: Playwright, profile: Path) -> BrowserContext:
    from playwright.sync_api import Error

    for channel in ("chrome", "msedge"):
        try:
            return pw.chromium.launch_persistent_context(
                str(profile), channel=channel, headless=False, locale=LOCALE
            )
        except Error:
            continue
    print("No Chrome or Edge here: getting Playwright's Chromium (once, about 150 MB)...")
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
    return pw.chromium.launch_persistent_context(str(profile), headless=False, locale=LOCALE)


def sign_in() -> dict[str, Any] | None:
    """Uber's session as Playwright storage state, or None if the window
    was closed or nobody signed in within WAIT_S."""
    from playwright.sync_api import sync_playwright

    profile = Path(tempfile.mkdtemp(prefix="huxley-uber-"))
    try:
        with sync_playwright() as pw:
            return _wait(_open(pw, profile))
    finally:
        _remove(profile)


def _remove(profile: Path) -> None:
    """The profile holds every cookie of the sign-in (Google's, Apple's):
    gone, or said where it is. Windows keeps files locked a moment after
    the browser closes."""
    for _ in range(10):
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return
        time.sleep(0.5)
    print(f"Couldn't delete the browser profile at {profile}: delete it yourself.")


def _wait(context: BrowserContext) -> dict[str, Any] | None:
    """Wait for the person to sign in; the session, or None."""
    try:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(START)
        page.bring_to_front()
        print("Sign in to Uber in the window that opened.", flush=True)
        started = last_note = time.monotonic()
        while time.monotonic() - started < WAIT_S:
            pages = [p for p in context.pages if not p.is_closed()]
            if not pages:
                print("The window was closed before you signed in.")
                return None
            if _signed_in(context, pages):
                time.sleep(3)  # the ride page's own cookies, set as it loads
                return only_uber(context.storage_state())
            if time.monotonic() - last_note > 60:
                last_note = time.monotonic()
                print("Still waiting for you to sign in...", flush=True)
            time.sleep(2)
        print("Nobody signed in within 30 minutes.")
        return None
    finally:
        context.close()


def send(host: str, person: str, state: dict[str, Any]) -> int:
    """Pipe it to the Huxley machine: stdin only, never the command line."""
    # install.sh links huxley-users into /usr/local/bin; a hand install
    # has it in ~/.local/bin, which a plain ssh command's PATH may lack.
    command = (
        'PATH="$HOME/.local/bin:/usr/local/bin:$PATH" '
        f"huxley-users secret set {shlex.quote(person)} rides uber_session"
    )
    print(f"Sending it to {host}...", flush=True)
    done = subprocess.run(
        ["ssh", "--", host, command], input=json.dumps(state), text=True, check=False
    )
    return done.returncode


SSH_FAILED = 255  # ssh's own: it never reached the machine
BUSY = 3  # huxley-users: they're using Huxley right now


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "host", help="the Huxley machine, as ssh reaches it (pi@raspberrypi.local)"
    )
    parser.add_argument("person", help="whose rides (huxley-users list on that machine)")
    args = parser.parse_args(argv)
    state = sign_in()
    if state is None:
        return 1
    if not state["cookies"]:
        print("Signed in, but no Uber cookies came with it: nothing sent.")
        return 1
    while True:
        code = send(args.host, args.person, state)
        if code == 0:
            print("Done: rides can use your Uber account now.")
            return 0
        if code == SSH_FAILED:
            print(f"Couldn't reach {args.host} with ssh (see above).")
        elif code == BUSY:
            print("Huxley is being used right now, so nothing was changed.")
        else:
            print(f"{args.host} didn't take it (see its message above).")
        try:
            input("Press Enter to send it again (no new sign-in), or Ctrl-C to stop. ")
        except (EOFError, KeyboardInterrupt):
            print()
            return code


if __name__ == "__main__":
    sys.exit(main())
