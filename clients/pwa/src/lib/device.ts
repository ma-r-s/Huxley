/**
 * One-shot device snapshot sent to the server log on every connection
 * (`client.device`). Layout bugs on real phones (white band under the
 * status bar, transcript bar off-screen) depend on the iOS version, the
 * standalone/browser mode and how each viewport unit resolves; without
 * this the server log can't tell an iOS 18 tab from an iOS 26 home-screen
 * app. `shell` and `audio` say which client this is: the native iOS app,
 * the home-screen web app or a browser tab, and whether audio runs through
 * the native plugin or WebAudio (an old app install falls back to web).
 */

import { Capacitor } from "@capacitor/core";
import { isNativeAudioAvailable } from "./audio/native.js";
import { canLocate } from "./location.js";

// iPhone/iPad, including iPadOS reporting itself as a Mac.
export const IS_IOS =
  typeof navigator !== "undefined" &&
  (/iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1));

/** Running as a home-screen web app (no browser chrome). */
export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  return (
    nav.standalone === true ||
    window.matchMedia("(display-mode: standalone)").matches
  );
}

function probePx(css: string): number {
  const el = document.createElement("div");
  el.style.cssText = `position:fixed;visibility:hidden;pointer-events:none;${css}`;
  document.body.appendChild(el);
  const rect = el.getBoundingClientRect();
  el.remove();
  return Math.round(rect.height);
}

export function deviceSnapshot(): Record<string, unknown> {
  const vv = window.visualViewport;
  const standalone = isStandalone();
  return {
    shell: Capacitor.isNativePlatform()
      ? "native_app"
      : standalone
        ? "home_screen"
        : "browser",
    audio: isNativeAudioAvailable() ? "native" : "web",
    ua: navigator.userAgent,
    standalone,
    inner: `${window.innerWidth}x${window.innerHeight}`,
    visual: vv ? `${Math.round(vv.width)}x${Math.round(vv.height)}` : null,
    screen: `${window.screen.width}x${window.screen.height}`,
    dpr: window.devicePixelRatio,
    safe_top: probePx("height:env(safe-area-inset-top)"),
    safe_bottom: probePx("height:env(safe-area-inset-bottom)"),
    lvh: probePx("height:100lvh"),
    dvh: probePx("height:100dvh"),
    svh: probePx("height:100svh"),
    visibility: document.visibilityState,
    // "1": it answers `location.wanted` (rides asks while pricing, T1.77).
    ...(canLocate(Capacitor.isNativePlatform()) ? { location: "1" } : {}),
  };
}
