// Front mode: what the front has said about the connection, reduced to
// one phase, and the status block shown under the orb for it.

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { FRONT_CLOSE } from "../../lib/front.js";
import type { FrontHalt, FrontStatus } from "../../lib/useWs.js";

export type FrontPhase =
  // Full screen, socket closed for good.
  | { kind: "invite"; message: string | null }
  | { kind: "over_quota"; message: string | null }
  // Under the orb.
  | {
      kind: "refused";
      state: "busy" | "error";
      message: string | null;
      retryAt: number | null;
    }
  | { kind: "waking" }
  | { kind: "connecting" }
  | { kind: "not_ready" };

const REFUSALS = ["over_quota", "revoked", "no_session", "busy", "error"];

/** Null: nothing front-specific, the normal status applies. */
export function frontPhase(s: {
  frontStatus: FrontStatus | null;
  frontHalt: FrontHalt | null;
  connected: boolean;
  sessionReady: boolean;
  sessionError: string | null;
}): FrontPhase | null {
  const st = s.frontStatus;
  const code = s.frontHalt?.code ?? null;
  // A refusal's own message; a close that came without one gets ours.
  const message = st && REFUSALS.includes(st.state) ? st.message : null;
  if (
    code === FRONT_CLOSE.NO_ACCESS ||
    st?.state === "revoked" ||
    st?.state === "no_session"
  ) {
    return { kind: "invite", message };
  }
  if (code === FRONT_CLOSE.OVER_QUOTA || st?.state === "over_quota") {
    return { kind: "over_quota", message };
  }
  if (code === FRONT_CLOSE.BUSY || code === FRONT_CLOSE.ERROR) {
    return {
      kind: "refused",
      state: code === FRONT_CLOSE.BUSY ? "busy" : "error",
      message,
      retryAt: s.frontHalt?.retryAt ?? null,
    };
  }
  if (st?.state === "busy" || st?.state === "error") {
    return { kind: "refused", state: st.state, message, retryAt: null };
  }
  if (!s.connected) return null; // the orb's own "Reconnecting"
  if (st?.state === "waking") return { kind: "waking" };
  if (!s.sessionReady) {
    return s.sessionError !== null
      ? { kind: "not_ready" }
      : { kind: "connecting" };
  }
  return null;
}

function useSecondsUntil(at: number | null): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (at === null) return undefined;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [at]);
  return at === null ? null : Math.max(0, Math.ceil((at - now) / 1000));
}

export function FrontStatusBlock({
  phase,
  onRetry,
}: {
  phase: FrontPhase;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const seconds = useSecondsUntil(
    phase.kind === "refused" ? phase.retryAt : null,
  );
  let line: string;
  let hint: string | null = null;
  switch (phase.kind) {
    case "waking":
      line = t("front.waking");
      hint = t("front.wakingHint");
      break;
    case "connecting":
      line = t("front.connecting");
      break;
    case "not_ready":
      line = t("front.notReady");
      break;
    case "refused":
      line =
        phase.message ??
        t(phase.state === "busy" ? "front.busy" : "front.error");
      if (seconds !== null) {
        hint =
          seconds > 0 ? t("front.retryIn", { seconds }) : t("front.retrying");
      }
      break;
    default:
      // Full-screen phases are drawn by the app, not here.
      line = phase.message ?? "";
  }
  return (
    <div className="hux-status" key={phase.kind} aria-live="polite">
      <div className="hux-status-line">{line}</div>
      {/* The retry countdown ticks every second: shown, not announced. */}
      {hint && (
        <div
          className="hux-hint"
          aria-live={phase.kind === "refused" ? "off" : undefined}
        >
          {hint}
        </div>
      )}
      {phase.kind === "refused" && phase.retryAt !== null && (
        <button
          className="hux-front-btn ghost"
          style={{ alignSelf: "center", marginTop: 6 }}
          onClick={onRetry}
        >
          {t("front.tryAgain")}
        </button>
      )}
    </div>
  );
}
