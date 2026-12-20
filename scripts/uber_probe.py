"""Probe Uber's Riders API with your own account (docs/research/uber-rides.md).

Uber's `request` scope is privileged, but it works without Uber's review for
the app's own developer (and up to 5 registered developers). This script checks
what an app made on developer.uber.com can really do from here.

It never books a real ride: `ride` only talks to Uber's sandbox, where the
trip is simulated and nobody is charged.

Status 2026-12-19: a new app gets no scopes at all until Uber's business
development team grants them, so `auth` fails until then (see the doc).

Setup:
  1. developer.uber.com -> create an app, add redirect URI
     http://localhost:8789/callback, note the client id and secret.
  2. Put them in ~/.config/huxley-uber/app.json:
     {"client_id": "...", "client_secret": "..."}   (chmod 600)

Usage (stdlib only, no dependencies):
  uv run python scripts/uber_probe.py auth        # browser sign-in, saves token
  uv run python scripts/uber_probe.py me          # who the token belongs to
  uv run python scripts/uber_probe.py products    # cars near the start point
  uv run python scripts/uber_probe.py estimate    # real fare + pickup ETA, no booking
  uv run python scripts/uber_probe.py ride        # SANDBOX: request, status, cancel

Start and end default to two public places (Villavicencio's centre and its
airport); pass --start LAT,LNG --end LAT,LNG to change them.
"""

from __future__ import annotations

import argparse
import http.server
import json
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

CONFIG_DIR = Path.home() / ".config" / "huxley-uber"
APP_FILE = CONFIG_DIR / "app.json"
TOKEN_FILE = CONFIG_DIR / "token.json"

AUTH_URL = "https://auth.uber.com/oauth/v2/authorize"
TOKEN_URL = "https://auth.uber.com/oauth/v2/token"
PROD = "https://api.uber.com/v1.2"
SANDBOX = "https://sandbox-api.uber.com/v1.2"
REDIRECT = "http://localhost:8789/callback"
SCOPES = "profile request"

# Public places only: the city centre and the airport (VVC).
DEFAULT_START = (4.142, -73.626)
DEFAULT_END = (4.168, -73.613)


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        sys.exit(f"missing {path} (see this script's docstring)")
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def _save_private(path: Path, data: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
    path.chmod(0o600)


def _http(
    method: str,
    url: str,
    *,
    token: str | None = None,
    form: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    headers = {"Accept-Language": "es_CO", "Accept": "application/json"}
    data: bytes | None = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw)
        except ValueError:
            return err.code, raw.decode(errors="replace")[:500]


def _show(label: str, status: int, payload: Any) -> None:
    print(f"\n== {label}: HTTP {status}")
    print(json.dumps(payload, indent=2, ensure_ascii=False)[:4000])


def cmd_auth(_: argparse.Namespace) -> None:
    app = _load(APP_FILE)
    state = secrets.token_urlsafe(16)
    got: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Listo. You can close this tab.")
            done.set()

        def log_message(self, *_: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 8789), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    params = {
        "client_id": app["client_id"],
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "scope": SCOPES,
        "state": state,
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    print(f"Sign in and allow the app:\n{url}\n")
    webbrowser.open(url)
    done.wait(timeout=600)
    server.shutdown()
    if got.get("state") != state or "code" not in got:
        sys.exit(f"no code came back: {sorted(got)} error={got.get('error')}")
    status, payload = _http(
        "POST",
        TOKEN_URL,
        form={
            "client_id": app["client_id"],
            "client_secret": app["client_secret"],
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT,
            "code": got["code"],
        },
    )
    if status != 200 or not isinstance(payload, dict):
        sys.exit(f"token exchange failed: HTTP {status} {payload}")
    _save_private(TOKEN_FILE, payload)
    print(
        f"token saved to {TOKEN_FILE}; scope={payload.get('scope')!r} "
        f"expires_in={payload.get('expires_in')}"
    )


def _token() -> str:
    return str(_load(TOKEN_FILE)["access_token"])


def _coords(text: str | None, default: tuple[float, float]) -> tuple[float, float]:
    if not text:
        return default
    lat, lng = text.split(",")
    return float(lat), float(lng)


def cmd_me(_: argparse.Namespace) -> None:
    status, payload = _http("GET", f"{PROD}/me", token=_token())
    # Print which fields came back, not the person's details.
    if isinstance(payload, dict):
        payload = {k: ("<set>" if v else v) for k, v in payload.items()}
    _show("me (values hidden)", status, payload)


def cmd_products(args: argparse.Namespace) -> None:
    lat, lng = _coords(args.start, DEFAULT_START)
    query = urllib.parse.urlencode({"latitude": lat, "longitude": lng})
    status, payload = _http("GET", f"{PROD}/products?{query}", token=_token())
    _show("products (production)", status, payload)


def _estimate(base: str, args: argparse.Namespace) -> tuple[int, Any]:
    start = _coords(args.start, DEFAULT_START)
    end = _coords(args.end, DEFAULT_END)
    body: dict[str, Any] = {
        "start_latitude": start[0],
        "start_longitude": start[1],
        "end_latitude": end[0],
        "end_longitude": end[1],
        "seat_count": 1,
    }
    if args.product:
        body["product_id"] = args.product
    return _http("POST", f"{base}/requests/estimate", token=_token(), body=body)


def cmd_estimate(args: argparse.Namespace) -> None:
    status, payload = _estimate(PROD, args)
    _show("requests/estimate (production, books nothing)", status, payload)


def cmd_ride(args: argparse.Namespace) -> None:
    """Sandbox only: request a simulated ride, read it back, cancel it."""
    token = _token()
    lat, lng = _coords(args.start, DEFAULT_START)
    query = urllib.parse.urlencode({"latitude": lat, "longitude": lng})
    status, products = _http("GET", f"{SANDBOX}/products?{query}", token=token)
    _show("sandbox products", status, products)
    if not args.product and isinstance(products, dict) and products.get("products"):
        args.product = products["products"][0]["product_id"]
    status, est = _estimate(SANDBOX, args)
    _show("sandbox estimate", status, est)
    fare_id = (est or {}).get("fare", {}).get("fare_id") if isinstance(est, dict) else None
    start = _coords(args.start, DEFAULT_START)
    end = _coords(args.end, DEFAULT_END)
    body: dict[str, Any] = {
        "product_id": args.product,
        "start_latitude": start[0],
        "start_longitude": start[1],
        "end_latitude": end[0],
        "end_longitude": end[1],
    }
    if fare_id:
        body["fare_id"] = fare_id
    status, ride = _http("POST", f"{SANDBOX}/requests", token=token, body=body)
    _show("SANDBOX requests (simulated, not a real car)", status, ride)
    if not isinstance(ride, dict) or "request_id" not in ride:
        return
    rid = ride["request_id"]
    status, cur = _http("GET", f"{SANDBOX}/requests/{rid}", token=token)
    _show("sandbox request status", status, cur)
    status, gone = _http("DELETE", f"{SANDBOX}/requests/{rid}", token=token)
    _show("sandbox cancel", status, gone)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["auth", "me", "products", "estimate", "ride"])
    parser.add_argument("--start", help="LAT,LNG")
    parser.add_argument("--end", help="LAT,LNG")
    parser.add_argument("--product", help="product_id (default: first offered)")
    args = parser.parse_args()
    {
        "auth": cmd_auth,
        "me": cmd_me,
        "products": cmd_products,
        "estimate": cmd_estimate,
        "ride": cmd_ride,
    }[args.command](args)


if __name__ == "__main__":
    main()
