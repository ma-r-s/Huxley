"""Spike for T1.71 (docs/rides.md): can a headless browser quote Uber rides
with Mario's own session, the way the rides skill's UberWeb provider would?

It only ever quotes. Nothing here presses "Pedir" (request): there is no code
path that clicks a booking button.

Usage (Playwright comes in through uv, nothing is added to the workspace):
  uv run --with playwright playwright install chromium     # once per machine
  uv run --with playwright python scripts/uber_web_spike.py login
      # a visible window: you sign in yourself (your SMS code); it waits up to
      # 3 hours on a profile kept in ~/.config/huxley-rides/profile and saves
      # the session to ~/.config/huxley-rides/session.json (chmod 600) the
      # moment you're signed in, printing where it is every 30 s
  uv run --with playwright python scripts/uber_web_spike.py quote --to "Aeropuerto Vanguardia"
  uv run --with playwright python scripts/uber_web_spike.py quote --to 4.1644,-73.6184 --from 4.142,-73.626
      # headless by default (--show to watch); prints JSON: resolved pickup and
      # destination, the place suggestions, every ride option with its price and
      # pickup minutes, and how long each step took

The session file is portable (Playwright storage state, not a Chrome profile),
so the same quote can then run on the Pi: copy the file over and run the same
command there. A sign-in page or any check from Uber stops the run with
"signed_out" or "challenge" and a screenshot next to the session; it never
tries to get past either.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Page, Playwright, sync_playwright

HOME_DIR = Path.home() / ".config" / "huxley-rides"
SESSION = HOME_DIR / "session.json"
SHOT = HOME_DIR / "last.png"
PROFILE = HOME_DIR / "profile"
LOGIN_WAIT_S = 3 * 60 * 60

BASE = "https://m.uber.com"
LOCALE = "es-CO"
TIMEZONE = "America/Bogota"

# Public place: Villavicencio's centre (same default as scripts/uber_probe.py).
DEFAULT_FROM = (4.142, -73.626)

SIGNED_IN = 'button[aria-label="Open profile menu"]'
# Signed out, Uber still draws the trip and lists the rides, but hides the
# prices behind this box instead of redirecting to its sign-in page.
PRICES_NEED_SIGN_IN = "Inicia sesión para ver"
# Signed in, the page writes "$ 15.993"; Chrome in English wrote "14.958 COP".
PRICE_TEXT = re.compile(r"\$\s?\d|\d\s?COP")
CHALLENGE_WORDS = ("captcha", "robot", "verifica que eres", "verify you are")
NOT_PLACES = (
    "Fija la ubicación",
    "Ver más resultados",
    "Buscar en otra ciudad",
    "Set location on map",
)
PRICE = re.compile(r"\$\s?([\d.]+)|([\d.]+)\s?COP")
MINUTES = re.compile(r"(\d+)\s*min\b")


class StopError(Exception):
    """Uber showed something a person must handle (sign-in or a check)."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


def _point(text: str) -> tuple[float, float] | None:
    parts = text.split(",")
    if len(parts) != 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None


def _place_param(lat: float, lng: float) -> str:
    return json.dumps({"latitude": lat, "longitude": lng}, separators=(",", ":"))


def _url_places(page: Page) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in urllib.parse.parse_qsl(urllib.parse.urlparse(page.url).query):
        try:
            data = json.loads(value)
        except ValueError:
            continue
        if isinstance(data, dict):
            out[key] = {
                k: data.get(k) for k in ("addressLine1", "addressLine2", "latitude", "longitude")
            }
    return out


def _check(page: Page) -> None:
    host = urllib.parse.urlparse(page.url).hostname or ""
    if host.startswith("auth.") or "/login" in page.url:
        raise StopError("signed_out", page.url.split("?")[0])
    body = page.inner_text("body", timeout=5000).lower()
    for word in CHALLENGE_WORDS:
        if word in body:
            raise StopError("challenge", word)


def _parse_option(text: str) -> dict[str, Any]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    name = re.sub(r"\d+$", "", lines[0]).strip() if lines else ""
    price = PRICE.search(text)
    minutes = MINUTES.search(text)
    return {
        "name": name,
        "price_cop": int((price.group(1) or price.group(2)).replace(".", "")) if price else None,
        "pickup_min": int(minutes.group(1)) if minutes else None,
        "text": " | ".join(lines),
    }


def _ride_options(page: Page) -> list[dict[str, Any]]:
    """Waits for priced rides or Uber's sign-in box, whichever comes first (the
    map keeps polling, so the network never goes idle)."""
    priced = page.locator('[role="option"]').filter(has_text=PRICE_TEXT)
    box = page.get_by_text(PRICES_NEED_SIGN_IN)
    priced.or_(box).first.wait_for(timeout=20000)
    if box.count() and not priced.count():
        raise StopError("signed_out", "prices hidden behind Uber's sign-in box")
    return [_parse_option(t) for t in priced.all_inner_texts()]


def _search(page: Page, query: str, steps: dict[str, float]) -> list[str]:
    """Uber's own destination box: type, wait for its suggestions, take the
    first real place, then wait for the page to move on (no fixed sleeps)."""
    mark = time.monotonic()
    box = page.get_by_role("combobox").nth(1)
    box.click()
    box.fill(query)
    options = page.locator('[role="listbox"] [role="option"]')
    first_word = re.compile(re.escape(query.split()[0]), re.IGNORECASE)
    options.filter(has_text=first_word).first.wait_for(timeout=10000)
    steps["search_suggestions_s"] = time.monotonic() - mark
    texts = [t.replace("\n", " | ") for t in options.all_inner_texts()]
    places = [t for t in texts if not PRICE_TEXT.search(t) and not t.startswith(NOT_PLACES)]
    if not places:
        raise StopError("no_place", query)
    mark = time.monotonic()
    options.filter(has_text=places[0].split(" | ")[0]).first.click()
    page.wait_for_url(re.compile(r"drop(%5B|\[)0"), timeout=10000)
    steps["search_pick_s"] = time.monotonic() - mark
    if "/product-selection" not in page.url:
        mark = time.monotonic()
        page.get_by_role("button", name=re.compile("^(Buscar|Search)$")).first.click()
        page.wait_for_url(re.compile("/product-selection"), timeout=10000)
        steps["search_go_s"] = time.monotonic() - mark
    return places


def _chromium_rss_mb() -> int:
    """Resident memory of Playwright's headless Chromium processes, in MB (ps
    works the same on macOS and Linux; your own Chrome and the sign-in window
    are not counted)."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,rss=,command="], capture_output=True, text=True)
    total_kb = 0
    for line in out.stdout.splitlines():
        pid, rss, command = [*line.strip().split(None, 2), "", "", ""][:3]
        if "ms-playwright" not in command or "headless" not in command or not rss.isdigit():
            continue
        # Linux: proportional memory (shared pages split between processes),
        # the honest total; elsewhere RSS, which counts shared pages each time.
        rollup = Path(f"/proc/{pid}/smaps_rollup")
        pss = (
            [ln for ln in rollup.read_text().splitlines() if ln.startswith("Pss:")]
            if rollup.exists()
            else []
        )
        total_kb += int(pss[0].split()[1]) if pss else int(rss)
    return total_kb // 1024


def quote(
    browser: Browser, origin: tuple[float, float], to: str, *, anonymous: bool = False
) -> dict[str, Any]:
    if not anonymous and not SESSION.exists():
        raise SystemExit(f"No session at {SESSION}: run `login` first (or --anonymous)")
    session = None if anonymous else str(SESSION)
    context = browser.new_context(storage_state=session, locale=LOCALE, timezone_id=TIMEZONE)
    page = context.new_page()
    steps: dict[str, float] = {}
    started = time.monotonic()
    result: dict[str, Any] = {"from": origin, "to_query": to, "anonymous": anonymous}
    try:
        pickup = urllib.parse.quote(_place_param(*origin))
        target = _point(to)
        if target:
            drop = urllib.parse.quote(_place_param(*target))
            page.goto(
                f"{BASE}/go/product-selection?pickup={pickup}&drop%5B0%5D={drop}",
                wait_until="domcontentloaded",
            )
        else:
            page.goto(f"{BASE}/go/drop?pickup={pickup}", wait_until="domcontentloaded")
        steps["load_s"] = time.monotonic() - started
        _check(page)
        if not target:
            mark = time.monotonic()
            result["suggestions"] = _search(page, to, steps)
            steps["search_s"] = time.monotonic() - mark
        mark = time.monotonic()
        try:
            result["options"] = _ride_options(page)
        finally:
            steps["options_s"] = time.monotonic() - mark
            result["chromium_rss_mb"] = _chromium_rss_mb()
            result["rides_listed"] = [
                re.sub(r"\d+$", "", t.splitlines()[0]).strip()
                for t in page.locator('[role="option"]').all_inner_texts()
                if t.strip()
            ]
        result["places"] = _url_places(page)
        result["outcome"] = "quoted"
    except StopError as stop:
        result["outcome"] = stop.kind
        result["detail"] = stop.detail
    except Exception as exc:  # the spike reports, it doesn't crash
        result["outcome"] = "failed"
        result["detail"] = f"{type(exc).__name__}: {exc}"[:300]
    landed = urllib.parse.urlparse(page.url)
    result["landed"] = f"{landed.hostname}{landed.path}"
    result["title"] = page.title()
    if result["outcome"] != "quoted":
        page.screenshot(path=str(SHOT))
        result["screenshot"] = str(SHOT)
    steps["total_s"] = time.monotonic() - started
    result["steps"] = {k: round(v, 2) for k, v in steps.items()}
    if not anonymous:
        context.storage_state(path=str(SESSION))
        SESSION.chmod(0o600)
    context.close()
    return result


def _signed_in(page: Page) -> bool:
    try:
        if page.locator(SIGNED_IN).count():
            return True
        return "Bienvenido de nuevo" in page.inner_text("body", timeout=2000)
    except Exception:  # mid-navigation: ask again on the next tick
        return False


def login(pw: Playwright) -> int:
    """A visible window on a profile kept on disk. It waits up to 3 hours,
    saves the session the moment you're signed in (or when you close the
    window signed in), and prints where it is every 30 s."""
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    HOME_DIR.chmod(0o700)
    context = pw.chromium.launch_persistent_context(
        str(PROFILE), headless=False, locale=LOCALE, timezone_id=TIMEZONE
    )
    page = context.pages[0] if context.pages else context.new_page()
    page.goto(f"{BASE}/go/home")
    page.bring_to_front()
    print("Sign in to Uber in the window (it waits up to 3 hours)...", flush=True)
    started = time.monotonic()
    last_note = 0.0
    signed = False
    while time.monotonic() - started < LOGIN_WAIT_S:
        pages = [p for p in context.pages if not p.is_closed()]
        if not pages:
            print("Window closed.", flush=True)
            break
        signed = any(_signed_in(p) for p in pages)
        if signed:
            break
        if time.monotonic() - last_note > 30:
            last_note = time.monotonic()
            where = [urllib.parse.urlparse(p.url) for p in pages]
            print(
                f"{int(time.monotonic() - started)}s: not signed in yet; "
                + ", ".join(f"{u.hostname}{u.path}" for u in where),
                flush=True,
            )
        time.sleep(3)
    if signed:
        context.storage_state(path=str(SESSION))
        SESSION.chmod(0o600)
        print(f"Signed in; session saved to {SESSION}", flush=True)
    else:
        print("Not signed in; nothing saved (the profile keeps any partial sign-in).", flush=True)
    context.close()
    return 0 if signed else 4


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="sign in yourself in a visible window; saves the session")
    q = sub.add_parser("quote", help="quote a ride headless (never books)")
    q.add_argument(
        "--to", required=True, help='a place to search ("Aeropuerto Vanguardia") or LAT,LNG'
    )
    q.add_argument(
        "--from",
        dest="origin",
        default=None,
        help="pickup LAT,LNG (default: Villavicencio centre)",
    )
    q.add_argument("--show", action="store_true", help="show the browser window")
    q.add_argument(
        "--anonymous", action="store_true", help="no session: what Uber shows a signed-out browser"
    )
    args = parser.parse_args()

    with sync_playwright() as pw:
        if args.command == "login":
            return login(pw)
        origin = _point(args.origin) if args.origin else DEFAULT_FROM
        if origin is None:
            parser.error("--from must be LAT,LNG")
        browser = pw.chromium.launch(headless=not args.show)
        HOME_DIR.mkdir(parents=True, exist_ok=True)
        result = quote(browser, origin, args.to, anonymous=args.anonymous)
        browser.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["outcome"] == "quoted" else 3


if __name__ == "__main__":
    sys.exit(main())
