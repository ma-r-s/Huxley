// Front mode full-screen pages: invite-only, out of time, welcome.

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Capacitor } from "@capacitor/core";
import { IS_IOS, isStandalone } from "../../lib/device.js";

function Screen({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      className="hux-front-screen"
      role="dialog"
      aria-modal="true"
      aria-label={label}
    >
      <div className="hux-front-screen-inner">{children}</div>
    </div>
  );
}

/** Signed out (401 on /api/me) or closed 4401 by the front. */
export function InviteOnlyScreen({ message }: { message?: string | null }) {
  const { t } = useTranslation();
  return (
    <Screen label={t("front.inviteOnly.title")}>
      <div className="hux-wordmark">huxley</div>
      <h1 className="hux-front-title">{t("front.inviteOnly.title")}</h1>
      {message && <p className="hux-front-lede">{message}</p>}
      <p className="hux-front-text">{t("front.inviteOnly.body")}</p>
    </Screen>
  );
}

/** Served by the front but `/api/me` never answered: the network. */
export function UnreachableScreen() {
  const { t } = useTranslation();
  return (
    <Screen label={t("front.unreachable.title")}>
      <div className="hux-wordmark">huxley</div>
      <h1 className="hux-front-title">{t("front.unreachable.title")}</h1>
      <p className="hux-front-text">{t("front.unreachable.body")}</p>
      <button
        className="hux-front-btn"
        autoFocus
        onClick={() => location.reload()}
      >
        {t("front.unreachable.retry")}
      </button>
    </Screen>
  );
}

/**
 * Closed 4402: no allowance left. No automatic retry; "Check again" (or
 * coming back to the page) reloads and asks the front afresh.
 */
export function OverQuotaScreen({ message }: { message?: string | null }) {
  const { t } = useTranslation();
  return (
    <Screen label={t("front.overQuota")}>
      <div className="hux-wordmark">huxley</div>
      <p className="hux-front-lede">{message ?? t("front.overQuota")}</p>
      <button
        className="hux-front-btn ghost"
        autoFocus
        onClick={() => location.reload()}
      >
        {t("front.checkAgain")}
      </button>
    </Screen>
  );
}

/** First visit. The Start tap is also the gesture that unlocks audio. */
export function WelcomeScreen({
  name,
  onStart,
}: {
  name: string;
  onStart: () => void;
}) {
  const { t } = useTranslation();
  // Safari's per-site mic setting only exists in the browser itself, not
  // in a home-screen copy or the native shell.
  const safariTip = IS_IOS && !isStandalone() && !Capacitor.isNativePlatform();
  return (
    <Screen label={t("front.welcome.label")}>
      <div className="hux-wordmark">huxley</div>
      {name && (
        <h1 className="hux-front-title">
          {t("front.welcome.greeting", { name })}
        </h1>
      )}
      <p className="hux-front-lede">{t("front.welcome.line")}</p>
      <div className="hux-front-eyebrow">{t("front.welcome.howTitle")}</div>
      <p className="hux-front-text">{t("front.welcome.how")}</p>
      <p className="hux-front-text dim">{t("front.welcome.why")}</p>
      {safariTip && (
        <div className="hux-front-tip">{t("front.welcome.safariTip")}</div>
      )}
      <button className="hux-front-btn" autoFocus onClick={onStart}>
        {t("front.welcome.start")}
      </button>
    </Screen>
  );
}
