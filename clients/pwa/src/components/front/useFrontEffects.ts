// Front mode effects that live outside the socket: the screen wake lock, the
// iOS stuck-socket reload and the reload on return to a halted page.

import { useEffect, useRef } from "react";
import { STUCK_CONNECTING_MS, frontStore } from "../../lib/front.js";

type LogFn = (event: string, data: Record<string, unknown>) => void;

let loggedUnsupported = false;

/**
 * Keep the screen on while `active` (connected) and the page is visible.
 * The browser drops the lock whenever the page hides; it is asked again on
 * every return. Outcomes go to the server log as `front.wake_lock`.
 */
export function useWakeLock(active: boolean, log: LogFn): void {
  const logRef = useRef(log);
  logRef.current = log;
  useEffect(() => {
    if (!active) return undefined;
    if (!("wakeLock" in navigator)) {
      if (!loggedUnsupported) {
        loggedUnsupported = true;
        logRef.current("front.wake_lock", { state: "unsupported" });
      }
      return undefined;
    }
    let sentinel: WakeLockSentinel | null = null;
    let requesting = false;
    let stopped = false;
    const request = () => {
      if (stopped || requesting) return;
      if (document.visibilityState !== "visible") return;
      if (sentinel !== null && !sentinel.released) return;
      requesting = true;
      navigator.wakeLock
        .request("screen")
        .then((s) => {
          if (stopped) {
            void s.release().catch(() => undefined);
            return;
          }
          sentinel = s;
          logRef.current("front.wake_lock", { state: "acquired" });
        })
        .catch((err: unknown) => {
          const e = err as { name?: string; message?: string };
          logRef.current("front.wake_lock", {
            state: "failed",
            name: e?.name ?? "unknown",
            message: String(e?.message ?? err).slice(0, 200),
          });
        })
        .finally(() => {
          requesting = false;
        });
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") request();
    };
    request();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (sentinel !== null && !sentinel.released) {
        void sentinel.release().catch(() => undefined);
      }
      sentinel = null;
    };
  }, [active]);
}

/**
 * iOS: after the app returns from the background, WebKit can leave new
 * WebSockets stuck in CONNECTING forever. On return, and once more
 * STUCK_CONNECTING_MS later (the socket opened on return is the one that
 * sticks), a socket that has been connecting longer than that is replaced
 * by reloading the page. The reason is kept and logged after the next
 * hello as `front.page_reload` (reason "stuck_connecting").
 */
export function useStuckSocketReload(
  enabled: boolean,
  connectingForMs: () => number | null,
): void {
  const probeRef = useRef(connectingForMs);
  probeRef.current = connectingForMs;
  useEffect(() => {
    if (!enabled) return undefined;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const check = (when: "on_return" | "after_return") => {
      if (document.visibilityState !== "visible") return;
      const ms = probeRef.current();
      if (ms === null || ms <= STUCK_CONNECTING_MS) return;
      frontStore.setReloadNote({
        reason: "stuck_connecting",
        when,
        connecting_ms: ms,
        at: Date.now(),
      });
      location.reload();
    };
    const onVisibility = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (document.visibilityState !== "visible") return;
      check("on_return");
      timer = setTimeout(() => {
        timer = null;
        check("after_return");
      }, STUCK_CONNECTING_MS + 500);
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (timer !== null) clearTimeout(timer);
    };
  }, [enabled]);
}

/**
 * Halted for good on this page (4401 no access, 4402 out of time): coming
 * back to the page reloads it, so a phone left on the "out of time" screen
 * overnight asks the front again in the morning. Logged after the next hello
 * as `front.page_reload` (reason "halt_return").
 */
export function useHaltedReturnReload(haltCode: number | null): void {
  useEffect(() => {
    if (haltCode === null) return undefined;
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      frontStore.setReloadNote({
        reason: "halt_return",
        code: haltCode,
        at: Date.now(),
      });
      location.reload();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [haltCode]);
}
