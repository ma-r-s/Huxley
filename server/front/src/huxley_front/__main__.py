"""`huxley-front [--config FILE]`: serve the front door (docs/multi-user.md)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import structlog
from aiohttp import web

from huxley_front.config import DEFAULT_CONFIG_PATH, load_config
from huxley_front.state import STATE
from huxley_front.web import build_app


def setup_logging() -> None:
    """JSON lines on stdout (the journal): `journalctl --user -u huxley-front -o cat`."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="huxley-front", description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    args = parser.parse_args(argv)
    setup_logging()
    cfg = load_config(args.config)
    log = structlog.get_logger()
    app = build_app(cfg)
    log.info(
        "front.start",
        bind=f"{cfg.bind_host}:{cfg.bind_port}",
        origin=cfg.public_origin,
        people=len(app[STATE].db.people()),
    )
    web.run_app(
        app,
        host=cfg.bind_host,
        port=cfg.bind_port,
        access_log=None,  # it would log invite tokens from URLs
        print=None,
        handle_signals=True,
    )


if __name__ == "__main__":
    main()
