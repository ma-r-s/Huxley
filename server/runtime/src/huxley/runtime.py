"""Process-level runtime: owns the lifelong AudioServer + a swappable
current Application.

A Huxley process runs ONE `Runtime`. The Runtime hosts ONE persona at a
time (`current_app`) — when a client reconnects with a different
`?persona=<name>` query string, the Runtime constructs a new
Application for that persona and atomically replaces `current_app`.
The TCP listener stays bound across swaps; only the per-persona stack
(storage, skills, provider, coordinator) churns.

See `docs/triage.md` T1.13 for the locked design + critic dispositions.

Responsibility split:

- `Runtime` owns `AudioServer` and `current_app`. It implements the
  swap algorithm (pre-validate new → atomic ref swap → background
  teardown of old). It also resolves the default persona at boot per
  the locked rule (env > single-persona autodiscovery > alphabetic).
- `Application` owns one persona's stack — reconstructed on each
  persona swap. It accepts a reference to the lifelong `AudioServer`
  so its `send_*` methods reach the active client; it does NOT install
  callbacks on `AudioServer` itself.

The `AudioServer`'s callbacks are bound to runtime-level `_shim_*`
methods that forward to `current_app._on_*`. This way the dispatch
target rebinds atomically when `current_app` changes — no need to tell
the AudioServer "your callbacks moved."
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from huxley.app import Application
from huxley.installer import InstallEvent, InstallResult, install_skill
from huxley.instance_lock import InstanceLock, acquire_instance_lock, lock_path_for_port
from huxley.loader import available_skill_names
from huxley.logging import setup_logging
from huxley.marketplace import fetch_marketplace
from huxley.persona import (
    PersonaError,
    _find_named_persona,
    list_personas,
    load_persona,
    pick_default_persona_name,
)
from huxley.persona_yaml import (
    load_persona_yaml,
    save_persona_yaml,
    set_skill_config,
    set_skill_enabled,
)
from huxley.server.server import AudioServer, iso_utc
from huxley.skills_state import build_skills_state
from huxley.storage.secrets import JsonFileSecrets

if TYPE_CHECKING:
    from huxley.config import Settings

logger = structlog.get_logger()


def git_commit(directory: Path) -> str | None:
    """`git rev-parse --short HEAD` of the checkout holding `directory`,
    or None (not a checkout, no git, git failed). `/health`'s `commit`:
    what the deploy script compares with the tag it just deployed."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = result.stdout.strip()
    return sha if result.returncode == 0 and sha else None


class Runtime:
    """Process-level orchestrator. See module docstring."""

    # How long a starting server waits for the previous one on the same
    # port to exit (see `huxley.instance_lock`). Longer than
    # `_SHUTDOWN_TIMEOUT_S`, the most a well-behaved old process takes.
    _INSTANCE_LOCK_TIMEOUT_S = 30.0
    # Cap on the final app shutdown in `run()`. A normal one takes a few
    # seconds (2026-10-12: 5.6 s, 3.5 s of it the session summary).
    _SHUTDOWN_TIMEOUT_S = 20.0

    def __init__(self, config: Settings) -> None:
        self._config = config
        # Single TCP listener for the process; lifelong across persona
        # swaps. Callbacks are runtime-level shims (see `_shim_*`).
        self.audio_server = AudioServer(
            host=config.server_host,
            port=config.server_port,
            on_wake_word=self._shim_wake_word,
            on_ptt_start=self._shim_ptt_start,
            on_ptt_stop=self._shim_ptt_stop,
            on_audio_frame=self._shim_audio_frame,
            on_reset=self._shim_reset,
            on_language_select=self._shim_language_select,
            on_list_sessions=self._shim_list_sessions,
            on_get_session=self._shim_get_session,
            on_delete_session=self._shim_delete_session,
            on_persona_select=self._shim_persona_select,
            on_get_skills_state=self._shim_get_skills_state,
            on_get_marketplace=self._shim_get_marketplace,
            on_restart_server=self._shim_restart_server,
            on_install_skill=self._shim_install_skill,
            on_set_skill_enabled=self._shim_set_skill_enabled,
            on_set_skill_config=self._shim_set_skill_config,
            on_set_skill_secret=self._shim_set_skill_secret,
            on_delete_skill_secret=self._shim_delete_skill_secret,
            get_hello_extras=self._get_hello_extras,
            on_client_presence=self._shim_client_presence,
            on_device_hello=self._shim_device_hello,
            get_health=self._get_health,
            # Firmware images live next to the server: `<cwd>/firmware/`
            # (gitignored; scripts/pi/README.md says how to offer one).
            firmware_dir=Path.cwd() / "firmware",
            # The same for the app on the user's phone (huxley.server.companion).
            companion_dir=Path.cwd() / "companion",
            device_token=config.device_token,
            admin_token=config.admin_token,
            connect_secret=config.connect_secret,
            event_token=config.event_token,
            event_names=frozenset(n.strip() for n in config.event_names.split(",") if n.strip()),
        )
        self.current_app: Application | None = None
        # Process facts for `/health`. Wall clock for `started_at`, the
        # monotonic clock for `uptime_s` (the Pi has no RTC: its wall
        # clock can jump at boot when NTP arrives).
        self._started_at_ms = int(time.time() * 1000)
        self._started_monotonic = time.monotonic()
        # Resolved in `run()`; None before that or outside a checkout.
        self._commit: str | None = None
        # Installed skills (entry points), read once in `run()`: installing
        # one restarts the process, and `/health` must not scan the venv
        # inside a handshake.
        self._installed_skills: list[str] | None = None
        # `HUXLEY_PERSONA_AT_BOOT`: the task starting the persona at boot
        # (`_boot_persona`). A connect while it runs waits for it instead
        # of taking the lazy-boot path. None when booting lazily.
        self._boot_task: asyncio.Task[None] | None = None
        # Background task that tears down the PREVIOUS Application
        # after a swap. Tracked so a rapid back-and-forth swap (A→B→A
        # within ~500ms) can await the in-flight teardown before
        # re-opening the same SQLite DB — fixes the WAL writer-lock
        # collision the critic flagged.
        self._teardown_task: asyncio.Task[None] | None = None
        # Serializes `_switch_to_persona` so two concurrent swap requests
        # (PWA in two tabs, StrictMode double-mount, rapid picker clicks)
        # can't race their reference-overwrite of `current_app`. Without
        # this, the LOSER's freshly-built Application is silently leaked
        # — never shutdown, holds open SQLite + FocusManager + a live
        # OpenAI session if `auto_connect=True`. Critic round 2 finding
        # §2; see docs/triage.md T1.13.
        self._swap_lock = asyncio.Lock()
        # Marketplace v2 Phase B — serializes the `load → mutate → save`
        # sequence on persona.yaml. Two concurrent shim writes (e.g. two
        # PWA tabs editing different skills against the same persona)
        # would race the read-modify-write without this — both load
        # the same on-disk version, both write, the second clobbers
        # the first's changes even though they touched different skill
        # blocks. Phase B critic round 1 finding 8.
        self._persona_write_lock = asyncio.Lock()
        # Marketplace v2 Phase D — serializes install operations so two
        # concurrent install requests don't race the same `uv add`
        # subprocess + `uv.lock` write. Distinct from `_persona_write_lock`
        # so a future-direction config write doesn't deadlock against
        # an in-flight install. Lock ordering: install acquires this
        # lock then `_persona_write_lock` (never the reverse). Phase D
        # planning critic finding §E.4.
        self._install_lock = asyncio.Lock()
        # Set when a restart is initiated (via `_perform_restart()`).
        # `run()` checks this after its normal shutdown sequence and,
        # if true, replaces the current process with `os.execv` instead
        # of returning normally. Idempotent — second call is a no-op.
        self._restart_after_shutdown = False
        # Tracks an in-flight install so concurrent connections see
        # the right state (Phase D critic §A8). Set on install start,
        # cleared on completion/failure. Pushed via hello extras as
        # `install_in_progress: {package, started_at_ms} | null`.
        self._install_in_progress: dict[str, Any] | None = None
        # T1.16 — last per-connection session-readiness error, if any.
        # Set when a `_shim_persona_select` call raises (lazy boot fails,
        # mid-session swap raises, etc.) so the next hello payload can
        # signal `session_ready: false` + a human-readable `session_error`
        # to the client. The PWA gates PTT off `session_ready` so the
        # user is never told "ready" when the server actually couldn't
        # bring up an Application. Cleared on the next successful
        # persona-select. See docs/triage.md T1.16.
        self._last_session_error: str | None = None
        self._shutdown_event = asyncio.Event()
        self._shutting_down = False
        # Held for the life of the process (set in `run()`); dropping the
        # reference would close the file and release the lock.
        self._instance_lock: InstanceLock | None = None

    # ── Lifecycle ───────────────────────────────────────────────────────

    async def run(self) -> None:
        """Process-wide lifecycle: setup logging + signals, run audio
        server until shutdown.

        **Lazy boot**: the runtime starts without a `current_app`. The
        first WebSocket connection drives persona selection via
        ``?persona=<name>``; the shim falls back to
        ``pick_default_persona_name`` if no query param is supplied.
        Cost: the very first PTT after a server start pays the
        Realtime handshake latency (~1-2s) since there's no
        preconnected session. Benefit: no ``HUXLEY_PERSONA=`` ceremony
        for development; the PWA picker is the single source of truth
        for which persona is active.

        If ``HUXLEY_PERSONA`` IS set in the environment, it still wins
        — the env var becomes the default the lazy fallback picks.

        **Persona at boot** (``HUXLEY_PERSONA_AT_BOOT=true``, production):
        right after the listener starts, ``_boot_persona`` brings up
        ``HUXLEY_PERSONA`` through the same swap path a first connect
        takes (auto-connect included), so reminders, Telegram and
        ``/health`` work with no client. A connect during that boot waits
        for it. A boot that fails leaves the server up and lazy: the next
        connect tries again, as it does today.

        **One server per port**: before anything else, take the instance
        lock (`huxley.instance_lock`), waiting up to
        `_INSTANCE_LOCK_TIMEOUT_S` for a previous server on the same port
        and working directory to finish shutting down. Taken before
        `setup_logging` so a start that has to give up does not rotate
        away the log of the process it was waiting for; the wait and a
        give-up go to stderr, the outcome to the new log
        (`runtime.instance_lock_acquired`).
        """
        lock_path = lock_path_for_port(self._config.server_port, Path.cwd())

        def _say_waiting(holder_pid: int | None) -> None:
            print(
                f"[huxley] another server (pid {holder_pid}) still holds {lock_path}; "
                f"waiting up to {self._INSTANCE_LOCK_TIMEOUT_S:.0f} s for it to exit",
                file=sys.stderr,
                flush=True,
            )

        lock_error: OSError | None = None
        waited_s, previous_pid = 0.0, None
        try:
            self._instance_lock, waited_s, previous_pid = await acquire_instance_lock(
                lock_path,
                timeout_s=self._INSTANCE_LOCK_TIMEOUT_S,
                on_wait=_say_waiting,
            )
        except OSError as exc:
            # The lock file can't be created or locked (read-only
            # directory, a filesystem without flock). Run unguarded rather
            # than not at all; said loudly below.
            lock_error = exc
            print(f"[huxley] instance lock unavailable: {exc}", file=sys.stderr, flush=True)

        log_file = self._config.log_file or Path("logs/huxley.log")
        setup_logging(
            level=self._config.log_level,
            json_output=self._config.log_json,
            log_file=log_file,
            log_keep_days=self._config.log_keep_days,
        )
        await logger.ainfo("huxley_starting")
        if lock_error is not None:
            await logger.awarning(
                "runtime.instance_lock_unavailable",
                path=str(lock_path),
                error=f"{type(lock_error).__name__}: {lock_error}",
                note="running without the one-server-per-port guard",
            )
        else:
            await logger.ainfo(
                "runtime.instance_lock_acquired",
                path=str(lock_path),
                pid=os.getpid(),
                waited_ms=round(waited_s * 1000),
                previous_pid=previous_pid,
            )

        # Validate at least one persona exists so we fail loudly NOW
        # (rather than on the first WS connect, which surfaces in the
        # client as a confusing handshake rejection). pick_default_persona_name
        # returns the first usable persona; we discard the value and
        # rely on the shim to pick at first-connect time. Env var still
        # influences the fallback inside the shim.
        if pick_default_persona_name(env_name=self._config.persona) is None:
            msg = "no personas could be discovered. Place a persona dir under ./personas/<name>/."
            raise PersonaError(msg)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self._signal_shutdown)

        # Startup facts for `/health` (and this log): the running code's
        # commit and the installed skills.
        self._commit = git_commit(Path(__file__).resolve().parent)
        self._installed_skills = available_skill_names()
        at_boot = self._config.persona_at_boot and self._config.persona is not None
        server_url = f"ws://{self._config.server_host}:{self._config.server_port}"
        await logger.ainfo(
            "huxley_ready",
            persona=self._config.persona if at_boot else None,
            persona_at_boot=self._config.persona_at_boot,
            commit=self._commit,
            note=(
                "persona starts now, before any client"
                if at_boot
                else "lazy boot: the first WS connect picks the persona"
            ),
            server=server_url,
        )
        print(
            f"\033[1;32m[Huxley] Server listening on {server_url}"
            + (
                f"; starting persona '{self._config.persona}' now"
                if at_boot
                else "; awaiting first client to pick persona"
            )
            + "\033[0m",
            flush=True,
        )

        server_task = asyncio.create_task(self.audio_server.run())
        if self._config.persona_at_boot:
            # Set before the first await below, so any connect sees it.
            self._boot_task = asyncio.create_task(
                self._boot_persona(), name="runtime.persona_boot"
            )
        await self._shutdown_event.wait()

        await logger.ainfo("huxley_shutting_down")
        # A restarted server waits on this process's instance lock, so a
        # shutdown that hangs (the session summary is an LLM call with no
        # timeout of its own) would keep the next server from ever
        # starting. A daemon timer, not `wait_for`: it also covers the
        # listener close, cancellations that get swallowed, and
        # `asyncio.run`'s own teardown and thread joins after `run()`.
        self._arm_shutdown_deadline()
        self._shutting_down = True
        # Before the listener closes: closing waits for every connection
        # handler, and one parked on the boot would hold it open.
        await self._settle_persona_boot()
        server_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await server_task

        await self._shutdown_apps()

        await logger.ainfo("huxley_stopped")

        # Marketplace v2 Phase D — if a restart was requested via
        # `_perform_restart()`, replace the current process with a
        # fresh exec of the same script + args. This NEVER returns
        # if successful. Done AFTER the normal shutdown so the
        # listener socket, SQLite WAL, and skill teardowns all run
        # before the new process inherits any FDs. Critic §A3.
        if self._restart_after_shutdown:
            await logger.ainfo(
                "runtime.restart_execv",
                argv0=sys.argv[0],
                argv=sys.argv,
            )
            os.execv(sys.argv[0], sys.argv)
            # Should not reach here; if execv fails, the process exits
            # via the launchd KeepAlive path (or via the user re-running
            # `uv run huxley` in dev). This raise is defense in depth so
            # a bug in execv doesn't leave a zombie process.
            msg = "os.execv returned unexpectedly"
            raise RuntimeError(msg)

    def _arm_shutdown_deadline(self) -> None:
        """Start the shutdown deadline (`_SHUTDOWN_TIMEOUT_S`). Daemon, so
        it never keeps a finished process alive; `os.execv` replaces the
        process, so it cannot fire into a restarted server."""
        timer = threading.Timer(self._SHUTDOWN_TIMEOUT_S, self._shutdown_deadline_expired)
        timer.daemon = True
        timer.start()

    def _shutdown_deadline_expired(self) -> None:
        """Runs on the timer thread: shutdown took too long. Log, then
        finish the restart if one was requested, else exit 1."""
        logger.error(
            "runtime.shutdown_timeout",
            timeout_s=self._SHUTDOWN_TIMEOUT_S,
            restart=self._restart_after_shutdown,
            note="exiting without a clean shutdown so the next server can start",
        )
        if self._restart_after_shutdown:
            with contextlib.suppress(OSError):
                os.execv(sys.argv[0], sys.argv)
        os._exit(1)

    async def _shutdown_apps(self) -> None:
        """Drain any in-flight teardown, then shut the current app down."""
        if self._teardown_task is not None and not self._teardown_task.done():
            with contextlib.suppress(Exception):
                await self._teardown_task

        if self.current_app is not None:
            with contextlib.suppress(Exception):
                await self.current_app.shutdown()

    def _signal_shutdown(self) -> None:
        self._shutdown_event.set()

    async def _perform_restart(self) -> None:
        """Marketplace v2 Phase D — graceful shutdown then `os.execv`
        of the same script + args.

        Returns to its caller (the WS handler) so the inbound frame
        finishes processing and the response can flush. Then the
        main `run()` coroutine wakes up, runs its normal shutdown
        sequence (cancel listener → drain teardown → shutdown app),
        and calls `os.execv` last.

        **Why exec instead of exit + supervisor**: works in both
        `uv run huxley` (terminal dev) and launchd (prod) without a
        wrapper. PID is preserved. The new process re-execs the same
        entry-point script with the same args, inherits env vars, and
        starts fresh.

        **Idempotent**: second call while one is in flight is a no-op.
        """
        if self._restart_after_shutdown:
            await logger.ainfo("runtime.restart.already_in_flight")
            return
        await logger.ainfo("runtime.restart_initiated")
        self._restart_after_shutdown = True
        self._shutdown_event.set()

    # -- Persona at boot (HUXLEY_PERSONA_AT_BOOT) ---------------------------

    async def _boot_persona(self) -> None:
        """Start `HUXLEY_PERSONA` with no client connected, through the
        swap path the first connect would take (auto-connect included).

        Never raises: a failure is logged and the server stays up with no
        persona, so the next connect retries through the lazy-boot path.
        Afterwards, with nobody connected, the app is told so (the same
        call a client leaving makes): content that starts before the
        first client starts held instead of playing to nobody."""
        name = self._config.persona
        if name is None or self._shutting_down:
            await logger.awarning(
                "runtime.persona_boot_skipped",
                reason="no_persona_configured" if name is None else "shutting_down",
                note=(
                    "HUXLEY_PERSONA_AT_BOOT needs HUXLEY_PERSONA; the first client picks"
                    if name is None
                    else "shutdown began before the boot ran"
                ),
            )
            return
        started = time.monotonic()
        await logger.ainfo("runtime.persona_boot_started", persona=name)
        try:
            await self._switch_to_persona(name, auto_connect=True)
        except Exception as exc:
            await logger.aexception(
                "runtime.persona_boot_failed",
                persona=name,
                error=f"{type(exc).__name__}: {exc}",
                elapsed_ms=round((time.monotonic() - started) * 1000),
                note="server stays up with no persona; the next client connect retries",
            )
            return
        app = self.current_app
        await logger.ainfo(
            "runtime.persona_boot_ready",
            persona=name,
            provider_connected=app.provider.is_connected if app is not None else False,
            client_connected=self.audio_server.has_client,
            elapsed_ms=round((time.monotonic() - started) * 1000),
        )
        if app is not None and not self.audio_server.has_client:
            await app.on_client_presence(False)

    async def _settle_persona_boot(self) -> None:
        """Shutdown during a boot: let it finish (bounded) so the app it
        started is shut down cleanly by `_shutdown_apps`, then give up."""
        task = self._boot_task
        if task is None or task.done():
            return
        done, _ = await asyncio.wait({task}, timeout=self._TEARDOWN_TIMEOUT_S)
        if done:
            return
        await logger.awarning(
            "runtime.persona_boot_abandoned",
            timeout_s=self._TEARDOWN_TIMEOUT_S,
            note="shutdown came during the persona boot, which did not finish in time",
        )
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # ── Persona swap algorithm ──────────────────────────────────────────

    # Cap on how long a swap will wait for the previous Application's
    # teardown (provider summary write, skill teardowns) to finish before
    # giving up. A buggy skill teardown that deadlocks an `await` would
    # otherwise stall every subsequent swap forever — DoSing the picker.
    # Critic round 2 finding §10. Ten seconds is generous for the LLM-
    # backed summary call (typical 1-3s) plus skill teardowns.
    _TEARDOWN_TIMEOUT_S = 10.0

    async def _switch_to_persona(
        self,
        name: str,
        *,
        auto_connect: bool = False,
        language: str | None = None,
        force: bool = False,
    ) -> None:
        """Build a new Application for `name`, atomically replace
        `current_app`, schedule old's teardown in the background.

        Pre-validates: builds new + starts before tearing down old. If
        `start()` fails, the OLD Application (if any) stays as
        `current_app` and the exception propagates so the caller can
        decide. If there was no `current_app` (first call at boot), the
        exception propagates and `current_app` stays None — the runtime
        can't serve until a working persona loads.

        Serialized via `_swap_lock` so concurrent calls (e.g. two-tab
        PWA, StrictMode double-mount) don't leak a freshly-built
        Application via reference-overwrite. Critic round 2 §2.

        `force=True` bypasses the same-persona short-circuit. Used by
        `_reload_current_persona()` (Phase B) to apply persona.yaml /
        secrets edits via a fresh load + setup_all without a process
        restart. A same-persona reload is the one exception to
        pre-validation: the persona.yaml load and the Application
        constructor still run first, but the old app is then stopped
        BEFORE the new one starts, because both would hold the same
        per-persona resources (SQLite DB, skill sessions). If the new
        start fails, the old PersonaSpec is started again
        (`_restore_after_failed_reload`) and the exception propagates.
        """
        async with self._swap_lock:
            old_app = self.current_app
            # T1.19 — compare against the directory basename (the
            # canonical id `?persona=` resolves against), NOT the YAML
            # display label `persona.name` (e.g. "Basic" vs dir
            # "basic"). The previous comparison fired a full swap +
            # Realtime handshake on every reconnect to a same-persona
            # whose dir/label disagreed — which is most of them. Same
            # id-vs-display-name foot-gun T1.13 fixed for the hello
            # extras `current_persona` field but missed in this
            # short-circuit.
            if not force and old_app is not None and old_app.persona.data_dir.parent.name == name:
                return  # no-op — already on this persona

            # Storage-lock-race fix (critic round 1): if a teardown task
            # is in flight, wait it before constructing a new Application
            # that would open the same SQLite DB. Critical for rapid
            # back-and-forth swap (A→B→A within ~500ms) where the OLD
            # shutdown's provider summary write may still be writing to
            # abuelos.db when the new abuelos opens it. Capped by
            # `_TEARDOWN_TIMEOUT_S` (round 2 §10) so a stuck teardown
            # doesn't block subsequent swaps forever — log + abandon.
            if self._teardown_task is not None and not self._teardown_task.done():
                await self._wait_bounded(
                    self._teardown_task,
                    what="previous_swap",
                    timeout_s=self._TEARDOWN_TIMEOUT_S,
                )
            self._teardown_task = None

            await logger.ainfo(
                "runtime.persona_swap_started",
                from_=old_app.persona.name if old_app else None,
                to=name,
            )

            persona_path = _find_named_persona(name)
            try:
                new_persona = load_persona(persona_path)
            except PersonaError:
                await logger.aexception("runtime.persona_load_failed", persona=name)
                raise

            # The constructor opens nothing, but it already resolves the
            # persona's skills (entry points, tool-name collisions), so a
            # broken persona fails here with the old app untouched.
            new_app = Application(
                self._config,
                new_persona,
                audio_server=self.audio_server,
                language=language,
            )

            # Same-persona reload (only reachable with `force`): the old
            # and new app would share this persona's SQLite DB, any skill
            # session a live client keeps locked (so that skill's new setup
            # could never start; see docs/skills/telegram.md) and every
            # other per-persona resource. Stop the old one first; pre-validation
            # cannot hold here. `_shim_persona_select` waits on
            # `_swap_lock`, so a connect during the gap does not mistake
            # `current_app is None` for a fresh boot.
            reloading = old_app is not None and old_app.persona.data_dir.parent.name == name
            if old_app is not None and reloading:
                await logger.ainfo("runtime.reload_stopping_old_app", persona=name)
                self.current_app = None
                # Kept in `_teardown_task` so a teardown that outlives the
                # bound stays referenced and later swaps / shutdown wait on it.
                self._teardown_task = asyncio.create_task(self._teardown_app(old_app))
                # Longer bound than a swap's: starting the new app while the
                # old one still holds the persona's files is the very thing
                # this ordering avoids.
                await self._wait_bounded(
                    self._teardown_task,
                    what="reload_old_app",
                    timeout_s=self._SHUTDOWN_TIMEOUT_S,
                )

            try:
                await new_app.start(auto_connect=auto_connect)
            except asyncio.CancelledError:
                # Cancelled mid-start (a shutdown giving up on a stuck
                # persona boot): close what it opened (DB, skill sessions,
                # provider socket) instead of leaking it, then stop.
                with contextlib.suppress(Exception):
                    await new_app.shutdown()
                await logger.awarning("runtime.persona_start_cancelled", persona=name)
                raise
            except Exception:
                # Cleanup partial init; OLD app (if any) untouched, unless
                # this was a reload, which already stopped it.
                with contextlib.suppress(Exception):
                    await new_app.shutdown()
                await logger.aexception("runtime.persona_start_failed", persona=name)
                if old_app is not None and reloading:
                    await self._restore_after_failed_reload(
                        old_app, auto_connect=auto_connect, language=language
                    )
                raise

            self.current_app = new_app
            # Recording follows the current persona: from here on its
            # recorder (or none) gets the server's audio, and the old
            # persona's closes what it had open.
            self.audio_server.set_recorder(new_app.recorder)
            # So is what only the owner can fix: the old app's must not
            # reach the new persona's clients (its `hello`, with no connect
            # yet, or a late failure of the old one's reconnect loop).
            self.audio_server.problem = new_app.problem
            await logger.ainfo(
                "runtime.persona_swap_committed",
                from_=old_app.persona.name if old_app else None,
                to=name,
            )

            # Push fresh skills_state to the connected client right after
            # the swap commits. The PWA's SkillsSheet caches the previous
            # persona's enabled-flags + current_config + secret_keys_set,
            # which would otherwise read as the new persona's state until
            # the user re-opened DeviceSheet and triggered a refetch.
            # Phase B's "refresh after write" flow uses the same push.
            try:
                payload = build_skills_state(self.current_app)
                await self.audio_server.send_skills_state(payload)
            except Exception:
                await logger.aexception("skills_state.swap_push_failed")

            if old_app is not None and not reloading:
                self._teardown_task = asyncio.create_task(self._teardown_app(old_app))

    async def _wait_bounded(
        self, task: asyncio.Task[None], *, what: str, timeout_s: float
    ) -> None:
        """Await a teardown for at most `timeout_s`.

        `shield` so the timeout doesn't cancel the underlying teardown:
        it still completes in the background; we just stop waiting on it
        (critic round 2 finding 10: a stuck teardown must not block every later
        swap). A teardown that raised was already logged inside
        `_teardown_app`; don't block the swap on a botched cleanup.
        """
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
        except TimeoutError:
            await logger.awarning(
                "runtime.teardown_timeout_abandoned",
                what=what,
                timeout_s=timeout_s,
                note="previous teardown still running; proceeding anyway",
            )
        except Exception:
            pass

    async def _restore_after_failed_reload(
        self,
        old_app: Application,
        *,
        auto_connect: bool,
        language: str | None,
    ) -> None:
        """A reload stopped the old app, then the new one failed to start.
        Bring the persona back as it was before the edit (the PersonaSpec
        the old app ran) so the user is not left with no assistant. If
        that fails too, record the error for the next hello."""
        name = old_app.persona.data_dir.parent.name
        app: Application | None = None
        try:
            app = Application(
                self._config,
                old_app.persona,
                audio_server=self.audio_server,
                language=language,
            )
            await app.start(auto_connect=auto_connect)
        except Exception as exc:
            if app is not None:
                with contextlib.suppress(Exception):
                    await app.shutdown()
            self._last_session_error = (
                f"persona '{name}' failed to reload: {exc.__class__.__name__}"
            )
            await logger.aexception("runtime.reload_restore_failed", persona=name)
            return
        self.current_app = app
        self.audio_server.set_recorder(app.recorder)
        await logger.awarning(
            "runtime.reload_restored_previous",
            persona=name,
            note="the edit did not apply; running the persona as it was before it",
        )

    async def _teardown_app(self, app: Application) -> None:
        try:
            await app.shutdown()
            await logger.ainfo("runtime.old_app_shutdown_complete", persona=app.persona.name)
        except Exception:
            await logger.aexception("runtime.old_app_shutdown_failed", persona=app.persona.name)

    async def _reload_current_persona(self) -> None:
        """Reload the active persona without changing identity.

        Marketplace v2 Phase B writes (toggle skill, edit config,
        edit secret) call this after persisting to disk so the
        running skills pick up the new state. Mechanism: the existing
        `_switch_to_persona` builds a new Application from a fresh
        persona.yaml load + runs setup_all on every skill, which is
        exactly what's needed — the only thing missing is the
        same-persona short-circuit, which `force=True` bypasses.

        Audio-wise this is heavier than just notifying skills: the old
        app shuts down first (session summary included, a few seconds),
        then the new one connects. For
        Phase B's config-time use case that's acceptable; mid-call
        config edits aren't a supported flow. Phase D (auto-install)
        uses a different path because the venv changes mid-run.

        No-op if no current persona is loaded (lazy-boot window).
        Failures are logged but not raised — the WS write callsite
        still acknowledges to the PWA so the user sees the disk
        write succeeded; the reload-failure shows up in the server
        log for diagnosis.
        """
        if self.current_app is None:
            await logger.ainfo("runtime.reload.no_current_app")
            return
        name = self.current_app.persona.data_dir.parent.name
        try:
            await self._switch_to_persona(
                name,
                auto_connect=True,
                language=self.current_app.active_language,
                force=True,
            )
        except Exception:
            await logger.aexception("runtime.reload_failed", persona=name)

    # ── AudioServer callback shims ──────────────────────────────────────
    #
    # AudioServer fires these for every wire event. Each shim forwards
    # to the active Application's handler. While `current_app` is None
    # (between bootstrap failure and shutdown, or before the first
    # successful persona load), we no-op — the WS still establishes but
    # no events route, and the next `?persona=` reconnect can recover.

    async def _shim_wake_word(self) -> None:
        if self.current_app is not None:
            await self.current_app.on_wake_word()

    async def _shim_ptt_start(self) -> None:
        if self.current_app is not None:
            await self.current_app.on_ptt_start()

    async def _shim_ptt_stop(self) -> None:
        if self.current_app is not None:
            await self.current_app.on_ptt_stop()

    async def _shim_audio_frame(self, pcm: bytes) -> None:
        if self.current_app is not None:
            await self.current_app.on_audio_frame(pcm)

    async def _shim_reset(self) -> None:
        if self.current_app is not None:
            await self.current_app.on_reset()

    async def _shim_language_select(self, language: str | None) -> None:
        if self.current_app is not None:
            await self.current_app.on_language_select(language)

    async def _shim_client_presence(self, present: bool) -> None:
        if self.current_app is not None:
            await self.current_app.on_client_presence(present)

    async def _shim_device_hello(self, data: dict[str, Any]) -> None:
        if self.current_app is not None:
            await self.current_app.on_device_hello(data)

    async def _shim_list_sessions(self) -> None:
        if self.current_app is not None:
            await self.current_app.on_list_sessions()

    async def _shim_get_session(self, session_id: int) -> None:
        if self.current_app is not None:
            await self.current_app.on_get_session(session_id)

    async def _shim_delete_session(self, session_id: int) -> None:
        if self.current_app is not None:
            await self.current_app.on_delete_session(session_id)

    async def _shim_get_marketplace(self) -> None:
        """Marketplace v2 Phase C — PWA opens the Marketplace tab.

        Fetches the canonical `huxley-registry/index.json` feed
        (cached for 1h), decorates with installed-status against the
        active venv's `huxley.skills` entry-point group, and replies
        via `send_marketplace_state`. Failures (offline, GitHub down,
        registry malformed) surface as `{error: <msg>, skills: []}`
        OR `{stale: true, ...}` when a previous fetch's cache is
        still serviceable."""
        try:
            payload = await fetch_marketplace()
        except Exception:
            await logger.aexception("marketplace.fetch_failed")
            payload = {
                "skills": [],
                "registry_version": None,
                "generated_at": None,
                "fetched_at_ms": 0,
                "stale": False,
                "error": "internal error fetching marketplace",
            }
        await self.audio_server.send_marketplace_state(payload)

    async def _shim_restart_server(self) -> None:
        """Marketplace v2 Phase D — manual restart trigger.

        Used by the DeviceSheet "Restart server" maintenance button.
        Refuses if a call/stream is active so the operator doesn't
        accidentally kill an audiobook or Telegram call. The PWA's
        Maintenance button is also gated client-side; this is
        defense in depth (covers ESP32 / future clients that don't
        gate UI-side). Phase D post-impl critic §2.

        The install-completion path calls `_perform_restart` directly
        (bypassing this gate) because the install shim already
        verified `is_busy` was false at the start.
        """
        if self.audio_server.is_busy:
            await logger.awarning(
                "runtime.restart_server.declined_in_call",
                claim=self.audio_server.has_active_claim,
                stream=self.audio_server.has_active_stream,
            )
            return
        await self._perform_restart()

    async def _shim_install_skill(self, package: str) -> None:
        """Marketplace v2 Phase D — PWA-driven install via `uv add`.

        Validates the package name (regex), gates against active
        claims/streams (mid-call install would interrupt the
        conversation), serializes via `_install_lock` so two
        concurrent installs don't race the workspace's `uv.lock`
        write, runs the subprocess via `huxley.installer.install_skill`,
        and on success triggers `_perform_restart` so the new entry
        point is visible to the freshly-execed Python.

        On failure: sends an `install_event` with `ok=False`; no
        restart. The PWA renders the error in the Marketplace card.

        Mid-call gating: if a claim or audio stream is active, refuse
        with a clear error rather than tearing down the call. Mirrors
        Phase B's `writesDisabled` pattern.
        """
        # Mid-call + mid-stream gate — refuses install while either
        # an InputClaim (Telegram call, voice memo) or a long-form
        # AudioStream (audiobook, radio) is active. Phase D post-impl
        # critic §1: streams were missing from the original gate;
        # the public `is_busy` accessor (Phase D §5) covers both.
        if self.audio_server.is_busy:
            await logger.awarning(
                "runtime.install_skill.declined_in_call",
                package=package,
                claim=self.audio_server.has_active_claim,
                stream=self.audio_server.has_active_stream,
            )
            await self.audio_server.send_install_event(
                {
                    "kind": "complete",
                    "package": package,
                    "ok": False,
                    "error_code": "in_call",
                    "error_message": (
                        "An audio call or playback is active. End it "
                        "before installing a skill — the install "
                        "restarts the server."
                    ),
                    "restart_required": False,
                },
            )
            return

        # Concurrency gate.
        if self._install_lock.locked():
            await logger.awarning(
                "runtime.install_skill.already_in_progress",
                package=package,
                in_progress=self._install_in_progress,
            )
            await self.audio_server.send_install_event(
                {
                    "kind": "complete",
                    "package": package,
                    "ok": False,
                    "error_code": "install_in_progress",
                    "error_message": (
                        "Another install is already running. Wait for "
                        "it to finish + the server to restart."
                    ),
                    "restart_required": False,
                },
            )
            return

        async with self._install_lock:
            # Track in-flight state so a new connection's hello extras
            # surface the install (Phase D planning critic §A8).
            import time

            self._install_in_progress = {
                "package": package,
                "started_at_ms": int(time.time() * 1000),
            }

            async def _emit(event: InstallEvent) -> None:
                # Forward installer's lifecycle events to the WS.
                # `started` is the only event the installer emits;
                # `complete` is sent by THIS shim (since it knows
                # the restart_required flag).
                await self.audio_server.send_install_event(
                    {
                        "kind": event.kind,
                        "package": event.package,
                        "ok": None,
                        "error_code": None,
                        "error_message": None,
                        "restart_required": False,
                    },
                )

            try:
                result: InstallResult = await install_skill(
                    package,
                    on_event=_emit,
                )
            finally:
                self._install_in_progress = None

            if not result.ok:
                await self.audio_server.send_install_event(
                    {
                        "kind": "complete",
                        "package": package,
                        "ok": False,
                        "error_code": result.error_code,
                        "error_message": result.error_message,
                        "restart_required": False,
                    },
                )
                return

            # Success path: send `complete` BEFORE triggering restart
            # so the PWA can flip its UI to "Restarting…" before the
            # WS dies. The WS frame should land in the kernel send
            # buffer before exec; we then schedule the restart so
            # this handler returns + the response actually flushes.
            await self.audio_server.send_install_event(
                {
                    "kind": "complete",
                    "package": package,
                    "ok": True,
                    "error_code": None,
                    "error_message": None,
                    "restart_required": True,
                },
            )
            await self._perform_restart()

    async def _shim_get_skills_state(self) -> None:
        """Marketplace v2 Phase A — PWA opens DeviceSheet's Skills section.

        Built at the runtime level (not on `current_app`) so the panel
        works during the lazy-boot window before any persona is
        selected: clients see the list of installed skills with
        `enabled=False` everywhere, ready to be turned on once a
        persona loads.

        T1.16 — always responds, even on internal exception. The
        previous "log + return" path left the PWA panel showing
        "Loading…" forever, with no way for the client to distinguish
        "request lost in flight" from "server raised an exception."
        On failure we send an empty payload + a status frame so the
        operator sees the trace in the log AND the user sees an empty
        skill list rather than a perpetual spinner.
        """
        try:
            payload = build_skills_state(self.current_app)
        except Exception:
            await logger.aexception("skills_state.build_failed")
            payload = {"skills": []}
            with contextlib.suppress(Exception):
                await self.audio_server.send_status(
                    "Could not load skills — see server log",
                )
        await self.audio_server.send_skills_state(payload)

    # ── Phase B write shims ──────────────────────────────────────────
    #
    # Each takes a validated payload from AudioServer (types coerced /
    # rejected upstream), persists to disk via the appropriate
    # primitive (`persona_yaml.set_skill_*` for YAML edits,
    # `JsonFileSecrets` for secrets), then triggers a hot reload of
    # the active persona so running skills pick up the new state.
    #
    # No-op when `current_app is None` (lazy-boot window) — there's
    # no persona.yaml to mutate. Failures during write or reload are
    # logged but not raised; the WS write callsite already acked the
    # frame, and Phase B's UX surfaces the failure via the next
    # `skills_state` push (which reflects the actual disk state).

    async def _shim_set_skill_enabled(self, skill_name: str, enabled: bool) -> None:
        if self.current_app is None:
            await logger.awarning(
                "runtime.set_skill_enabled.no_current_app",
                skill=skill_name,
            )
            return
        persona_path = self.current_app.persona.data_dir.parent / "persona.yaml"
        try:
            async with self._persona_write_lock:
                data = await asyncio.to_thread(load_persona_yaml, persona_path)
                set_skill_enabled(data, skill_name, enabled)
                await asyncio.to_thread(save_persona_yaml, persona_path, data)
        except Exception:
            await logger.aexception(
                "runtime.set_skill_enabled.write_failed",
                skill=skill_name,
                enabled=enabled,
            )
            return
        await logger.ainfo(
            "runtime.set_skill_enabled.persisted",
            skill=skill_name,
            enabled=enabled,
        )
        await self._reload_current_persona()

    async def _shim_set_skill_config(self, skill_name: str, config: dict[str, Any]) -> None:
        if self.current_app is None:
            await logger.awarning(
                "runtime.set_skill_config.no_current_app",
                skill=skill_name,
            )
            return
        persona_path = self.current_app.persona.data_dir.parent / "persona.yaml"
        try:
            async with self._persona_write_lock:
                data = await asyncio.to_thread(load_persona_yaml, persona_path)
                set_skill_config(data, skill_name, config)
                await asyncio.to_thread(save_persona_yaml, persona_path, data)
        except Exception:
            await logger.aexception(
                "runtime.set_skill_config.write_failed",
                skill=skill_name,
            )
            return
        await logger.ainfo(
            "runtime.set_skill_config.persisted",
            skill=skill_name,
            keys=sorted(config.keys()),
        )
        await self._reload_current_persona()

    async def _shim_set_skill_secret(self, skill_name: str, key: str, value: str) -> None:
        if self.current_app is None:
            await logger.awarning(
                "runtime.set_skill_secret.no_current_app",
                skill=skill_name,
                key=key,
            )
            return
        # The skill's secrets dir lives at <persona>/data/secrets/<name>/.
        # JsonFileSecrets handles its own asyncio.Lock for atomic write
        # + 0700/0600 perms; we hold the persona write lock too so a
        # secret write doesn't interleave with a yaml write that's
        # changing the skill's enabled-state.
        secrets_dir = self.current_app.persona.data_dir / "secrets" / skill_name
        secrets = JsonFileSecrets(secrets_dir)
        try:
            async with self._persona_write_lock:
                await secrets.set(key, value)
        except Exception:
            await logger.aexception(
                "runtime.set_skill_secret.write_failed",
                skill=skill_name,
                key=key,
            )
            return
        await logger.ainfo(
            "runtime.set_skill_secret.persisted",
            skill=skill_name,
            key=key,
        )
        await self._reload_current_persona()

    async def _shim_delete_skill_secret(self, skill_name: str, key: str) -> None:
        if self.current_app is None:
            await logger.awarning(
                "runtime.delete_skill_secret.no_current_app",
                skill=skill_name,
                key=key,
            )
            return
        secrets_dir = self.current_app.persona.data_dir / "secrets" / skill_name
        secrets = JsonFileSecrets(secrets_dir)
        try:
            async with self._persona_write_lock:
                await secrets.delete(key)
        except Exception:
            await logger.aexception(
                "runtime.delete_skill_secret.write_failed",
                skill=skill_name,
                key=key,
            )
            return
        await logger.ainfo(
            "runtime.delete_skill_secret.persisted",
            skill=skill_name,
            key=key,
        )
        await self._reload_current_persona()

    async def _shim_persona_select(self, name: str | None, language: str | None) -> None:
        """Fired by AudioServer on each new connection with the
        `?persona=<name>` and `?lang=<code>` query params parsed out.
        Triggers a swap if the name differs from the current persona;
        the language is threaded into the new Application so its
        OpenAI session opens in the requested language from the start
        (avoids a "open in default → on_language_select fires →
        disconnect+reconnect to switch language" cascade that leaked
        a spurious CONVERSING→IDLE state to the new client mid-swap,
        firing the error tone and breaking PTT for the user). Critic
        round 3 finding from Mario's smoke.

        Failures are caught and logged — we do NOT propagate them to
        AudioServer because that would crash the WS handshake.

        Lazy-boot: when `current_app is None` (the post-startup state
        before any client has connected), this is the **first**
        connection driving persona selection. If the client supplied
        `?persona=<name>` we use it; otherwise we fall back to
        `pick_default_persona_name` (HUXLEY_PERSONA env var if set,
        else single-persona autodiscovery, else alphabetic-first). The
        first PTT pays the Realtime handshake latency in this state;
        every subsequent connect is fast because `current_app` stays
        live until process shutdown.

        Eager-connects (`auto_connect=True`) so the user's first PTT
        after the swap reaches a CONVERSING session instead of being
        rejected by the IDLE-state guard. Critic round 2 §4."""
        # HUXLEY_PERSONA_AT_BOOT: the boot may still be starting the
        # persona. Wait for it rather than starting a second one (or, on
        # a different `?persona=`, swapping mid-start). It never raises;
        # if it failed, `current_app` is None and the lazy path retries.
        boot = self._boot_task
        if boot is not None and not boot.done():
            await logger.ainfo("runtime.connect_waits_for_persona_boot", requested=name)
            await asyncio.wait({boot})
        # A swap or same-persona reload in flight can have
        # `current_app` at None for a few seconds (the reload stops the
        # old app before starting the new one). Wait for it, so this
        # connect doesn't take the lazy-boot path and swap to the
        # default persona once the reload commits. The hello goes out
        # after this returns, so the client just waits for it.
        if self._swap_lock.locked():
            async with self._swap_lock:
                pass

        # Shutting down (a connect parked on the boot, or one arriving
        # while shutdown waits for it): start nothing new.
        if self._shutting_down:
            await logger.ainfo(
                "runtime.persona_select_skipped", reason="shutting_down", requested=name
            )
            return

        # Lazy-boot path: no current_app yet. Pick a name (env var
        # default if no query param was supplied) and bring it up.
        if self.current_app is None:
            chosen = name or pick_default_persona_name(env_name=self._config.persona)
            if chosen is None:
                # No personas at all — Runtime.run() validated this
                # already, so reaching here means the personas/ dir
                # got deleted between boot and first connect. Log and
                # let the WS handshake proceed with no app; the client
                # will see no `current_persona` and surface "no
                # personas available."
                await logger.awarning(
                    "runtime.lazy_boot.no_persona_pickable",
                    requested=name,
                    env=self._config.persona,
                )
                self._last_session_error = "no personas available"
                await logger.awarning(
                    "runtime.session_failed",
                    reason="no_persona_pickable",
                    requested=name,
                )
                return
            try:
                await self._switch_to_persona(chosen, auto_connect=True, language=language)
            except Exception as exc:
                await logger.aexception(
                    "runtime.lazy_boot.first_swap_failed",
                    persona=chosen,
                )
                # T1.16 — capture the failure for the next hello so the
                # client sees `session_ready: false` instead of being
                # told "IDLE" on a half-initialized server. Also send
                # the explicit status frame (kept from Phase D post-
                # impl critic §3 for the user-visible message).
                err_msg = f"persona '{chosen}' failed to load: {exc.__class__.__name__}"
                self._last_session_error = err_msg
                await logger.awarning(
                    "runtime.session_failed",
                    reason="lazy_boot_swap_failed",
                    persona=chosen,
                    error=err_msg,
                )
                with contextlib.suppress(Exception):
                    await self.audio_server.send_status(
                        f"Persona '{chosen}' failed to load — see server log "
                        f"(~/Library/Logs/Huxley/huxley.log)"
                    )
            else:
                # Lazy boot succeeded. Clear any stale error from a
                # previous failed connect (state is per-runtime, not
                # per-connection — last connect wins).
                self._last_session_error = None
                await logger.ainfo("runtime.session_ready", persona=chosen)
            return

        if name is None:
            # No persona requested on a subsequent connect — same-persona
            # path. The subsequent `on_language_select` callback handles
            # a language flip. Existing app is healthy, so clear any
            # stale error from an earlier failed connect.
            self._last_session_error = None
            return
        # Compare against directory basename (the canonical id ?persona=
        # resolves), NOT persona.name (the YAML display label). Same
        # id-vs-display foot-gun the post-T1.13 fix locked down for
        # PersonaSummary.name and the hello extras current_persona.
        if self.current_app.persona.data_dir.parent.name == name:
            # Same persona; let `on_language_select` (fired right after
            # by AudioServer) handle a language change if any.
            self._last_session_error = None
            return
        try:
            await self._switch_to_persona(name, auto_connect=True, language=language)
        except Exception as exc:
            await logger.aexception("runtime.persona_swap_via_query_failed", persona=name)
            # T1.16 — explicit user-visible status; the previous
            # current_app is still serving, so `session_ready` stays
            # true (existing persona works). The error tells the user
            # *which* requested swap failed without breaking the live
            # session.
            err_msg = f"persona '{name}' swap failed: {exc.__class__.__name__}"
            with contextlib.suppress(Exception):
                await self.audio_server.send_status(
                    f"Could not switch to '{name}' — staying on current persona (see server log)"
                )
            await logger.awarning(
                "runtime.session_degraded",
                reason="persona_swap_via_query_failed",
                requested=name,
                error=err_msg,
            )
        else:
            self._last_session_error = None
            await logger.ainfo("runtime.session_ready", persona=name)

    # ── Hello payload extras (T1.13 additive fields) ───────────────────

    def _get_hello_extras(self) -> dict[str, object]:
        """Inject `current_persona` + `available_personas` into the
        hello payload at handshake time. Strict additive — old clients
        ignore unknown keys, so no protocol bump is required.

        `available_personas` is enumerated fresh on each connection;
        cheap (single directory listing) and means a persona added to
        `./personas/` while the server is running shows up without a
        restart.

        `current_persona` is the **directory basename** (the canonical
        id `?persona=` resolves against), NOT `PersonaSpec.name` which
        is the YAML's display label (`"Basic"`, `"Chief"`, ...). The
        PWA picker compares this against `available_personas[].name`
        which is also the directory basename, so both must agree.
        Conflating them was the regression that made post-swap UI show
        the wrong active row even when the swap actually landed (the
        same id-vs-display-name foot-gun the post-T1.13 fix locked
        down for `available_personas` but missed here).
        """
        # T1.16 — explicit session-readiness signal so the PWA can gate
        # PTT + orb-hint on a real "the server can actually serve a
        # turn right now" boolean instead of inferring it from the
        # state frame (which says IDLE on a half-initialized server).
        # Ready iff there's a current_app AND no captured per-connection
        # error from `_shim_persona_select`. `session_error` carries
        # the human-readable reason when not ready.
        session_ready = self.current_app is not None and self._last_session_error is None
        return {
            "current_persona": (
                self.current_app.persona.data_dir.parent.name if self.current_app else None
            ),
            "available_personas": [
                {
                    "name": s.name,
                    "display_name": s.display_name,
                    "language": s.language,
                }
                for s in list_personas()
            ],
            # Marketplace v2 Phase D — surface in-flight install so a
            # new tab connecting mid-install knows the server is about
            # to restart (planning critic §A8). Null in steady state.
            "install_in_progress": self._install_in_progress,
            "session_ready": session_ready,
            "session_error": self._last_session_error,
        }

    # -- GET /health (docs/protocol.md "HTTP: /health") ---------------------

    def _get_health(self) -> dict[str, object]:
        """The runtime's part of `/health`; `AudioServer` adds `client`,
        `walkie_last_seen` and `recording` and serves it.

        Synchronous and read-only: built from what the runtime already
        holds, no probes. `ok` is true when a persona is running and its
        voice provider session is connected."""
        app = self.current_app
        provider_connected = app is not None and app.provider.is_connected
        # Proactive turns waiting for a listener (T1.44): an old wait is a
        # proactive turn nobody has heard, worth a caregiver alert.
        waiting, oldest_wait_s = (
            app.coordinator.waiting_summary() if app is not None else (0, None)
        )
        return {
            "ok": provider_connected,
            "pid": os.getpid(),
            "started_at": iso_utc(self._started_at_ms),
            "uptime_s": round(time.monotonic() - self._started_monotonic, 1),
            "commit": self._commit,
            "persona": app.persona.data_dir.parent.name if app is not None else None,
            "session": (
                {
                    "state": app.state_machine.state.name,
                    "provider_connected": provider_connected,
                }
                if app is not None
                else None
            ),
            # What only the owner can fix (T1.69, T1.75): what the client
            # shows, for the owner's tools (`huxley-users show`).
            "problem": app.problem if app is not None else None,
            "skills": self._skills_health(app),
            "injects_waiting": waiting,
            "oldest_inject_wait_s": oldest_wait_s,
        }

    def _skills_health(self, app: Application | None) -> dict[str, str]:
        """Each installed skill: `ok` (running in the current persona),
        `failed` (its setup raised; the registry disabled it) or
        `disabled` (installed, not in the persona). Empty with no persona."""
        if app is None:
            return {}
        if self._installed_skills is None:  # run() fills it; tests may not
            self._installed_skills = available_skill_names()
        skills = dict.fromkeys(self._installed_skills, "disabled")
        skills.update(dict.fromkeys(app.skill_registry.skill_names, "ok"))
        skills.update(dict.fromkeys(app.skill_registry.disabled_skill_names, "failed"))
        return dict(sorted(skills.items()))
