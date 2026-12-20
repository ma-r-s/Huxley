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
SIGNED_IN = 'button[aria-label="Open profile menu"]'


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


def _signed_in(page: Page) -> bool:
    from playwright.sync_api import Error

    try:
        return page.url.startswith("https://m.uber.com/") and page.locator(SIGNED_IN).count() > 0
    except Error:  # mid-navigation: ask again on the next tick
        return False


def _open(pw: Playwright, profile: Path) -> BrowserContext:
    from playwright.sync_api import Error

    for channel in ("chrome", "msedge"):
        try:
            return pw.chromium.launch_persistent_context(
                str(profile), channel=channel, headless=False
            )
        except Error:
            continue
    print("No Chrome or Edge here: getting Playwright's Chromium (once, about 150 MB)...")
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
    return pw.chromium.launch_persistent_context(str(profile), headless=False)


def sign_in() -> dict[str, Any] | None:
    """Uber's session as Playwright storage state, or None if the window
    was closed or nobody signed in within WAIT_S."""
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="huxley-uber-") as profile, sync_playwright() as pw:
        context = _open(pw, Path(profile))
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
                if any(_signed_in(p) for p in pages):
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
    done = subprocess.run(["ssh", host, command], input=json.dumps(state), text=True, check=False)
    return done.returncode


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
    code = send(args.host, args.person, state)
    if code == 0:
        print("Done: rides can use your Uber account now.")
    else:
        print(f"It didn't reach {args.host} (ssh said {code}); sign in again to retry.")
    return code


if __name__ == "__main__":
    sys.exit(main())
