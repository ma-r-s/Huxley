import { useState, useEffect, useRef, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { useWs } from "./lib/useWs.js";
import { Capacitor } from "@capacitor/core";
import { MicCapture } from "./lib/audio/capture.js";
import {
  isNativeAudioAvailable,
  NativeCapture,
  NativePlayback,
} from "./lib/audio/native.js";
import { AudioPlayback } from "./lib/audio/playback.js";
import { deriveOrbState } from "./lib/orbState.js";
import { Orb } from "./components/Orb.js";
import { TranscriptDrawer } from "./components/TranscriptDrawer.js";
import { SessionsSheet } from "./components/SessionsSheet.js";
import { SessionDetailSheet } from "./components/SessionDetailSheet.js";
import { SkillConfigSheet } from "./components/SkillConfigSheet.js";
import { SkillsSheet } from "./components/SkillsSheet.js";
import { DeviceSheet } from "./components/DeviceSheet.js";
import { LogsSheet } from "./components/LogsSheet.js";
import { ClientEventPanel } from "./components/ClientEventPanel.js";
import { TweaksPanel } from "./components/TweaksPanel.js";
import { DiagnosticPanel } from "./components/DiagnosticPanel.js";
import type { OrbState, Appearance, AppState } from "./types.js";
import type { Tweaks } from "./components/TweaksPanel.js";
import { DEFAULT_APPEARANCE } from "./types.js";
import i18next, {
  SUPPORTED_LANGUAGES,
  type LanguageCode,
  saveLanguage,
} from "./i18n/index.js";
import { IS_IOS } from "./lib/device.js";
import {
  IOS_BROWSER_MIC_ECHO_CANCELLATION,
  allowanceWarning,
  detectFront,
  ensureTimezone,
  frontStore,
  postPersona,
  type FrontDetection,
  type FrontMe,
} from "./lib/front.js";
import {
  InviteOnlyScreen,
  OverQuotaScreen,
  UnreachableScreen,
  WelcomeScreen,
} from "./components/front/FrontScreens.js";
import { TryCards } from "./components/front/TryCards.js";
import {
  AboutSheet,
  FeedbackSheet,
  PersonaSheet,
} from "./components/front/FrontSheets.js";
import {
  FrontStatusBlock,
  frontPhase,
} from "./components/front/FrontStatus.js";
import {
  useHaltedReturnReload,
  useStuckSocketReload,
  useWakeLock,
} from "./components/front/useFrontEffects.js";

// T1.13: the runtime pushes `available_personas` + `current_persona`
// in every hello payload, so the PWA discovers personas at runtime.
// `VITE_HUXLEY_PERSONAS` is gone; one process now hosts every persona
// the directory ./personas/ contains. The picker reads
// `ws.availablePersonas` + `ws.currentPersona`; switching personas is
// `ws.selectPersona(name)` which closes the WS and reopens with
// `?persona=<name>` against the same URL. See docs/protocol.md.

// ── Appearance persistence ────────────────────────────────────────────────
const APPEARANCE_KEY = "huxley-appearance";
function loadAppearance(): Appearance {
  try {
    const raw = localStorage.getItem(APPEARANCE_KEY);
    if (raw) return { ...DEFAULT_APPEARANCE, ...JSON.parse(raw) };
  } catch {
    /* ignore */
  }
  return { ...DEFAULT_APPEARANCE };
}
function saveAppearance(a: Appearance) {
  try {
    localStorage.setItem(APPEARANCE_KEY, JSON.stringify(a));
  } catch {
    /* ignore */
  }
}

// ── Singleton audio instances ─────────────────────────────────────────────
// iOS app with the native audio plugin: record and play in the app's own
// process (lib/audio/native.ts). Otherwise (browsers, or an app binary
// installed before the plugin existed): web audio.
const NATIVE_AUDIO = isNativeAudioAvailable();
const NATIVE_APP = Capacitor.isNativePlatform();
const mic: MicCapture | NativeCapture = NATIVE_AUDIO
  ? new NativeCapture()
  : new MicCapture();
const playback: AudioPlayback | NativePlayback = NATIVE_AUDIO
  ? new NativePlayback()
  : new AudioPlayback();
// Walkie-talkie mic: on the web it's held while talking plus this long
// after release, so a quick follow-up ("sí") doesn't pay the reopen cost,
// then muted. In the app it closes the moment the button is released
// (releaseWhenIdle): replies then play through the main speaker instead of
// the earpiece, and the mic indicator turns off.
mic.releaseWhenIdle = NATIVE_APP;
const MIC_LINGER_MS = NATIVE_APP ? 0 : 5000;

/** Call mode streams the mic continuously; (re)open it if it isn't. */
function ensureCallMic(trigger: string): void {
  if (mic.active && mic.hasStream) return;
  void mic
    .open()
    .then(() => {
      mic.active = true;
      mic.onEvent?.("call_mic_recovered", { trigger });
    })
    .catch(() => undefined);
}

// Front mode on an iOS browser (Safari / home-screen web app; the native
// shell records through its plugin): see IOS_BROWSER_MIC_ECHO_CANCELLATION.
const FRONT_IOS_BROWSER = IS_IOS && !NATIVE_APP;
function configureFrontMic(): void {
  if (FRONT_IOS_BROWSER && mic instanceof MicCapture) {
    mic.echoCancellation = IOS_BROWSER_MIC_ECHO_CANCELLATION;
  }
}
// Once per page, after the first hello (lib/front.ts).
let frontMicLogged = false;

// Which world we're in decides everything else (lib/front.ts): served by
// huxley-front to an invited tester, or the developer workbench. Nothing
// renders and no socket opens until `/api/me` answers.
export function App() {
  const [detection, setDetection] = useState<FrontDetection | null>(null);
  useEffect(() => {
    let alive = true;
    void detectFront().then((d) => {
      if (!alive) return;
      if (d.kind !== "workbench") {
        // Testers get the English UI whatever the phone's language; not
        // saved, so the workbench keeps its own pick.
        void i18next.changeLanguage("en");
      }
      // Before anything can acquire the mic (the first tap does).
      if (d.kind === "front") configureFrontMic();
      setDetection(d);
    });
    return () => {
      alive = false;
    };
  }, []);
  if (detection === null) return null;
  if (detection.kind === "signed_out") return <InviteOnlyScreen />;
  if (detection.kind === "unreachable") return <UnreachableScreen />;
  return <HuxleyApp front={detection.kind === "front" ? detection.me : null} />;
}

// `front`: set when served by huxley-front (tester mode): the workbench's
// developer surfaces are hidden and the front's own screens shown.
function HuxleyApp({ front }: { front: FrontMe | null }) {
  const isFront = front !== null;
  const ws = useWs({ front: isFront });
  const { t, i18n } = useTranslation();

  // ── PTT state ────────────────────────────────────────────────────────────
  const [pttHeld, setPttHeld] = useState(false);
  const [pttPendingStart, setPttPendingStart] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const pttHeldRef = useRef(false);
  const pttPendingRef = useRef(false);
  // Physical finger/key state, separate from the PTT turn state: the mic
  // opens asynchronously, and a release during that await must cancel the
  // press instead of latching PTT on.
  const fingerDownRef = useRef(false);
  const pressIdRef = useRef(0);
  // The last release's ptt_stop, sent once the mic has flushed.
  const pttStopPendingRef = useRef<Promise<void>>(Promise.resolve());

  // ── UI state ─────────────────────────────────────────────────────────────
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  type SheetKind =
    | "sessions"
    | "session-detail"
    | "device"
    | "logs"
    | "skills"
    | "skill-config"
    | "front-personas"
    | "front-about"
    | "front-feedback"
    | null;
  const [activeSheet, setActiveSheet] = useState<SheetKind>(null);
  // Sheet-mount fade-up animation should only run when entering the
  // sheet stack from the home view. Transitions BETWEEN sheets
  // (Skills → SkillConfig, Sessions → SessionDetail, etc.) skip the
  // animation because the new sheet's `opacity: 0` start would let
  // the previous sheet briefly show through. The ref tracks the
  // previous render's `activeSheet`; if the previous was non-null
  // and the current is non-null, we're transitioning sheet → sheet,
  // so suppress the animation. The ref updates AFTER render commits,
  // so during the very render where `activeSheet` flips null →
  // something, the ref still reads `null` (= animate).
  const prevActiveSheetRef = useRef<SheetKind>(null);
  const sheetClass =
    prevActiveSheetRef.current !== null && activeSheet !== null
      ? "hux-sheet hux-sheet-no-anim"
      : "hux-sheet";
  useEffect(() => {
    prevActiveSheetRef.current = activeSheet;
  }, [activeSheet]);
  // Marketplace v2 Phase A — which skill the user just tapped in
  // DeviceSheet's Skills section. Null when no detail sheet is open.
  // Reset when DeviceSheet closes so a future open doesn't reuse a
  // stale selection.
  const [activeSkillName, setActiveSkillName] = useState<string | null>(null);

  // Marketplace v2 Phase D — pending install confirmation. When the
  // user taps a Marketplace card, this holds the registry entry the
  // confirmation modal renders. Cleared on confirm (install fires)
  // or cancel (modal dismissed).
  const [pendingInstall, setPendingInstall] = useState<
    import("./types.js").MarketplaceEntry | null
  >(null);

  // Phase D — when an install completes successfully + the post-restart
  // reconnect lands, fetch fresh marketplace_state so the card flips
  // to "Installed ✓", then clear the install state. The detection:
  // installState.status === "success-restarting" + ws.connected goes
  // false (server os.execv) → true (reconnect).
  useEffect(() => {
    if (isFront || !ws.installState) return;
    if (ws.installState.status === "success-restarting" && ws.connected) {
      // Reconnected after restart. Refresh the registry feed (cache
      // was wiped by the restart) so the card shows installed=true.
      ws.requestMarketplace();
      ws.requestSkillsState();
      // Brief delay so the user sees "Installed ✓" land in the panel
      // before we clear the modal — feels more confirmatory.
      const t = setTimeout(() => ws.clearInstallState(), 600);
      return () => clearTimeout(t);
    }
    return undefined;
  }, [isFront, ws.installState, ws.connected, ws]);
  const [booted, setBooted] = useState(false);
  const [bootOrbState, setBootOrbState] = useState<OrbState>("wake");

  // ── Appearance ───────────────────────────────────────────────────────────
  const [appearance, setAppearance] = useState<Appearance>(loadAppearance);
  const patchAppearance = useCallback((patch: Partial<Appearance>) => {
    setAppearance((prev) => {
      const next = { ...prev, ...patch };
      saveAppearance(next);
      return next;
    });
  }, []);

  // ── Tweaks (dev panel) ────────────────────────────────────────────────────
  const [tweaksOpen, setTweaksOpen] = useState(
    () =>
      !isFront &&
      typeof window !== "undefined" &&
      new URLSearchParams(window.location.search).has("tweaks"),
  );

  // ── Client-event panel (dev) — fire arbitrary `client_event` from the
  // PWA for testing skill subscriptions registered via
  // `ctx.subscribe_client_event`. Bound to Shift+E (locked Stage-4 DoD).
  const [eventPanelOpen, setEventPanelOpen] = useState(false);
  // T1.21 — diagnostic panel (Ctrl+Shift+\ or `?diag=1`). Always-on
  // observability for the WebSocket link: bidirectional frame log,
  // connection lifecycle, ping RTT, server snapshot. Opens initially
  // when the URL has `?diag=1` so a screenshot link can include it.
  const [diagOpen, setDiagOpen] = useState(() => {
    if (isFront || typeof window === "undefined") return false;
    const params = new URLSearchParams(window.location.search);
    return params.get("diag") === "1";
  });
  const [tweaks, setTweaks] = useState<Tweaks>({
    redHue: appearance.redHue,
    redChroma: appearance.redChroma,
    redLight: appearance.redLight,
    expressiveness: appearance.expressiveness,
    fontPair: appearance.fontPair,
    theme: appearance.theme,
    accent: appearance.accent,
    demoState: null,
    deviceFrame: "auto",
  });

  // ── System dark mode ─────────────────────────────────────────────────────
  const [systemDark, setSystemDark] = useState(
    () =>
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-color-scheme: dark)").matches,
  );
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const h = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener("change", h);
    return () => mq.removeEventListener("change", h);
  }, []);

  // ── Persona state ────────────────────────────────────────────────────────
  // Source of truth lives on the server: `ws.availablePersonas` is
  // the picker's list, `ws.currentPersona` is the active persona's
  // name (the chip text). Both arrive in every `hello` payload so
  // they refresh on (re)connect; null until the first hello.
  const personas = ws.availablePersonas ?? [];
  // Front mode: the person's persona, the same on all their devices (the
  // front picks it at connect; the app only names it until the hello).
  const [frontStartPersona] = useState(() => (front ? front.persona : null));
  // Front mode: a pick being saved, or one the front didn't take.
  const [personaPick, setPersonaPick] = useState<"saving" | "failed" | null>(
    null,
  );
  // The pick the sheet is waiting on: a later pick, or closing the sheet,
  // makes an earlier answer stale (it may not touch the sheet).
  const personaPickSeq = useRef(0);
  // Defensive fallback only matters for the boot window before the
  // first hello arrives. Once connected, `ws.currentPersona` is the
  // canonical answer.
  const selectedPersonaId =
    ws.currentPersona ?? frontStartPersona ?? personas[0]?.name ?? "abuelos";
  // Header chip + status messages should show the human-readable
  // display_name ("Basic", "Abuelo"), NOT the canonical id ("basic",
  // "abuelos") which is the picker's wire identity. Resolve via the
  // available_personas list; fall back to the id capitalized if the
  // hello hasn't arrived yet (boot window).
  const selectedPersonaLabel =
    front?.personas.find((p) => p.name === selectedPersonaId)?.label ??
    personas.find((p) => p.name === selectedPersonaId)?.display_name ??
    ws.currentPersona ??
    "huxley";

  // ── Language state ───────────────────────────────────────────────────────
  // i18n.language is initialized from localStorage / navigator on module
  // import (see `src/i18n/index.ts`). Keep a reactive mirror so the
  // DeviceSheet's picker re-renders when the user flips languages and
  // so the WebSocket `?lang=<code>` reflects the current selection on
  // reconnect. `handleLanguagePick` persists + swaps both sides (client
  // UI catalog and server persona resolution) in one user action.
  const [language, setLanguageState] = useState<LanguageCode>(
    () => (i18n.language as LanguageCode) ?? "es",
  );
  const handleLanguagePick = useCallback(
    (code: LanguageCode) => {
      if (code === language) return;
      setLanguageState(code);
      saveLanguage(code);
      void i18n.changeLanguage(code);
      ws.setLanguage(code);
    },
    [language, i18n, ws],
  );

  // ── Sessions (T1.12) ─────────────────────────────────────────────────────
  // SessionsSheet pulls `ws.sessionsList` (fetched on mount via
  // `ws.listSessions()`); SessionDetailSheet pulls `ws.sessionDetail`
  // for the row identified by `activeSessionId`. Server is the source
  // of truth — no local cache beyond what useWs holds.
  const [activeSessionId, setActiveSessionId] = useState<number | null>(null);

  // -- Front mode (tester) UI --
  const [welcomed, setWelcomed] = useState(
    () => !isFront || frontStore.welcomed(),
  );
  // What Huxley calls them; the About sheet changes it.
  const [frontName, setFrontName] = useState(() => front?.person.name ?? "");
  const [triesHidden, setTriesHidden] = useState<string[]>(() =>
    isFront ? frontStore.triesHidden() : [],
  );
  // First visit: the time zone goes to the front before the socket opens
  // (the front restarts the person's Huxley for it). Shown as connecting.
  const [frontTzPending, setFrontTzPending] = useState(
    () => front !== null && front.timezone === null,
  );
  const phase = !isFront
    ? null
    : frontTzPending
      ? ({ kind: "connecting" } as const)
      : frontPhase({
          frontStatus: ws.frontStatus,
          frontHalt: ws.frontHalt,
          connected: ws.connected,
          sessionReady: ws.sessionReady,
          sessionError: ws.sessionError,
        });
  // A full-screen front page is up: the orb behind it takes no presses.
  const frontCovered =
    isFront &&
    (!welcomed || phase?.kind === "invite" || phase?.kind === "over_quota");
  const allowanceNote = isFront
    ? allowanceWarning(ws.frontAllowance ?? front.allowance)
    : null;
  // Screen stays on while connected and visible (lib/front.ts).
  useWakeLock(isFront && ws.connected, ws.sendClientEvent);
  // iOS: a socket stuck connecting after a background return reloads the page.
  useStuckSocketReload(isFront && IS_IOS, ws.connectingForMs);
  // No access / out of time: coming back to the page asks the front again
  // (a home-screen app resumed the next morning must not stay "out of time").
  useHaltedReturnReload(
    isFront && ws.frontHalt !== null && ws.frontHalt.retryAt === null
      ? ws.frontHalt.code
      : null,
  );
  // The stage behind a full-screen front page takes no focus or input.
  const stageRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    stageRef.current?.toggleAttribute("inert", frontCovered);
  }, [frontCovered]);

  // ── Boot wake animation ───────────────────────────────────────────────────
  useEffect(() => {
    setBootOrbState("wake");
    const t = setTimeout(() => {
      setBootOrbState("idle");
      setBooted(true);
    }, 2400);
    return () => clearTimeout(t);
  }, []);

  // ── Audio wiring ──────────────────────────────────────────────────────────
  useEffect(() => {
    ws.setOnAudio((data) => playback.play(data));
    ws.setOnAudioClear(() => playback.stop());
    ws.setOnThinkingTone(
      () => playback.playThinkingTone(),
      () => playback.stopThinkingTone(),
    );
    ws.setOnSetVolume((level) => playback.setVolume(level));
    ws.setOnStreamStarted((prerollMs) => {
      if (prerollTimerRef.current !== null)
        clearTimeout(prerollTimerRef.current);
      prerollDoneRef.current = false;
      if (prerollMs <= 0) {
        prerollDoneRef.current = true;
      } else {
        prerollTimerRef.current = setTimeout(() => {
          prerollDoneRef.current = true;
          prerollTimerRef.current = null;
        }, prerollMs);
      }
    });
    ws.setOnModelSpeakingFalse((done) => {
      playback.onceIdle(done);
    });
    mic.onFrame = (data) => ws.sendAudio(data);
    mic.onEvent = (event, data) => ws.sendClientEvent(event, data ?? {});
    playback.micOpen = () => mic.holdsSession;
    playback.onEvent = (event, data) => ws.sendClientEvent(event, data ?? {});
    // Open the WS with the user's currently-selected language. Server
    // resolves the persona itself per the locked rule (env >
    // single-persona autodiscovery > alphabetic-first-with-loud-log).
    // Subsequent language flips go through `ws.setLanguage()`;
    // persona swaps go through `ws.selectPersona(name)`. Both close
    // the WS and reopen with the relevant query param.
    // Front mode: no `?lang=` (each persona speaks its own language) and
    // the persona chosen above, once the time zone is with the front.
    let unmounted = false;
    if (front !== null) {
      ws.setOnHello(() => {
        if (!frontMicLogged) {
          frontMicLogged = true;
          ws.sendClientEvent("front.mic_constraints", {
            echo_cancellation:
              mic instanceof MicCapture ? mic.echoCancellation : null,
            ios_browser: FRONT_IOS_BROWSER,
            audio: NATIVE_AUDIO ? "native" : "web",
          });
        }
        const reload = frontStore.takeReloadNote();
        if (reload !== null) {
          ws.sendClientEvent("front.page_reload", reload);
        }
      });
      // StrictMode runs this effect twice; only the live mount connects.
      void ensureTimezone(front).then(() => {
        setFrontTzPending(false);
        if (!unmounted) ws.connect(undefined, null, frontStartPersona);
      });
    } else {
      ws.connect(undefined, language);
    }
    return () => {
      unmounted = true;
      ws.disconnect();
      mic.release("unmount");
      playback.destroy();
      if (prerollTimerRef.current !== null)
        clearTimeout(prerollTimerRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── Pre-roll gate: bars hidden until the earcon/intro has finished ────────
  // prerollDoneRef flips true after a setTimeout(prerollMs) started synchronously
  // inside onmessage. prerollMs is computed from the earcon byte length by the
  // skill and sent in stream_started, so it's exact — no magic numbers.
  const prerollDoneRef = useRef(false);
  const prerollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // ── Error tone on unexpected session drop ─────────────────────────────────
  // Only if the session is still down after DROP_TONE_DELAY_MS: the server
  // refreshes the voice session every ~50 min (T1.35) and comes back within
  // ~3 s; beeping over the music for that would be a false alarm.
  const DROP_TONE_DELAY_MS = 5000;
  const prevAppStateRef = useRef<AppState>("IDLE");
  const dropToneTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    const prev = prevAppStateRef.current;
    if (
      (prev === "CONNECTING" || prev === "CONVERSING") &&
      ws.appState === "IDLE"
    ) {
      if (dropToneTimerRef.current === null) {
        dropToneTimerRef.current = setTimeout(() => {
          dropToneTimerRef.current = null;
          playback.playErrorTone();
        }, DROP_TONE_DELAY_MS);
      }
    } else if (ws.appState !== "IDLE" && dropToneTimerRef.current !== null) {
      clearTimeout(dropToneTimerRef.current); // back in time: no alarm
      dropToneTimerRef.current = null;
    }
    prevAppStateRef.current = ws.appState;
  }, [ws.appState]);
  useEffect(
    () => () => {
      if (dropToneTimerRef.current !== null)
        clearTimeout(dropToneTimerRef.current);
    },
    [],
  );

  // ── Skill continuous mode: open mic unconditionally ───────────────────────
  useEffect(() => {
    if (ws.inputMode === "skill_continuous") {
      void (async () => {
        try {
          await mic.open();
          mic.active = true;
        } catch {
          setMicError(t("mic.cannotOpen"));
        }
      })();
    } else if (
      ws.inputMode === "assistant_ptt" &&
      !pttHeldRef.current &&
      !pttPendingRef.current
    ) {
      mic.active = false;
      mic.scheduleIdle(MIC_LINGER_MS, "claim_ended");
    }
  }, [ws.inputMode]);

  // ── Keyb shortcut: Ctrl+Shift+T toggles tweaks ────────────────────────────
  useEffect(() => {
    if (isFront) return undefined; // no developer panels for testers
    const h = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.shiftKey && e.key === "T") setTweaksOpen((v) => !v);
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [isFront]);

  // ── Keyb shortcut: Shift+E toggles the client-event dev panel ────────────
  // Looser binding than Ctrl+Shift+T (no Ctrl) because the panel is
  // explicitly aimed at quick testing during development. The PTT
  // keyboard handler at the bottom of this file ignores keypresses
  // when a panel is open, so opening this panel doesn't accidentally
  // fire PTT.
  useEffect(() => {
    if (isFront) return undefined; // no developer panels for testers
    const h = (e: KeyboardEvent) => {
      // Ignore if focus is in a typeable element — let the user type
      // capital E into existing inputs without launching the panel.
      const target = e.target as HTMLElement | null;
      const isInput =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.isContentEditable;
      if (isInput) return;
      if (
        e.shiftKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        e.key === "E"
      ) {
        e.preventDefault();
        setEventPanelOpen((v) => !v);
      }
      // T1.21 — Ctrl+Shift+\ (or Cmd+Shift+\ on macOS) toggles the
      // diagnostic panel. Backslash is unbound in Chrome / Safari /
      // Firefox by default on macOS, so no shortcut conflict. The
      // event reports `e.key === "\\"` regardless of platform.
      if (
        e.shiftKey &&
        (e.ctrlKey || e.metaKey) &&
        !e.altKey &&
        (e.key === "\\" || e.key === "|")
      ) {
        e.preventDefault();
        setDiagOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [isFront]);

  // ── PTT logic ─────────────────────────────────────────────────────────────
  const activatePtt = useCallback(() => {
    setPttPendingStart(false);
    pttPendingRef.current = false;
    // A superseded press may have scheduled an idle after this press's
    // open() cancelled it; it would mute the mic mid-turn.
    mic.cancelIdle();
    mic.active = true;
    setPttHeld(true);
    pttHeldRef.current = true;
    playback.playTone();
    ws.pttStart();
  }, [ws]);

  // Activate PTT as soon as CONVERSING is reached (pending start)
  useEffect(() => {
    if (pttPendingRef.current && ws.appState === "CONVERSING") {
      activatePtt();
    }
  }, [ws.appState, activatePtt]);

  const pressPtt = useCallback(async () => {
    if (!ws.connected) return;
    // T1.16 — don't open a turn when the server has explicitly told
    // us it's not ready (lazy-boot persona load failed, swap raised,
    // etc.). The orb-hint surfaces the session_error string from the
    // hello payload so the user sees *why* PTT is disabled instead
    // of pressing-and-getting-nothing.
    if (!ws.sessionReady) return;
    if (pttHeldRef.current || pttPendingRef.current) return;
    const pressId = ++pressIdRef.current;
    fingerDownRef.current = true;
    setMicError(null);
    ws.sendClientEvent("ptt_press", { mic_stream: mic.hasStream });
    // Both audio contexts must be started before the first await: iOS only
    // honors resume() inside the gesture itself. Playback isn't awaited:
    // its sounds queue until it runs.
    void playback.unlock();
    try {
      await mic.open();
    } catch (err) {
      // iOS refuses to (re)acquire the mic from a press: only a finger lift
      // counts as a gesture. The release of this press primes it (see the
      // gesture listener below), so the next press works. A real refusal
      // stays NotAllowedError on the lift too and shows as accessDenied.
      // Details land in the log as client.mic_acquire_failed.
      const name = (err as { name?: string })?.name;
      setMicError(
        t(
          // A page on plain http has no microphone to ask for: no
          // permission will fix it (T1.69).
          !window.isSecureContext
            ? "mic.needsHttps"
            : name === "NotAllowedError"
              ? "mic.pressAgain"
              : "mic.accessDenied",
        ),
      );
      return;
    }
    // Released (or pressed again) while the mic was opening. Starting the
    // turn now would latch PTT on with no release coming: the orb stuck in
    // "listening" and the server waiting for a commit that never arrives.
    if (!fingerDownRef.current || pressIdRef.current !== pressId) {
      ws.sendClientEvent("ptt_released_during_mic_open", {
        superseded: pressIdRef.current !== pressId,
      });
      // Only the latest press may schedule the mute; a superseded one
      // would land it under the newer press's turn.
      if (pressIdRef.current === pressId) {
        mic.scheduleIdle(MIC_LINGER_MS, "released_during_open");
      }
      return;
    }
    // T1.13: preload the persona-swap earcon now that the AudioContext
    // is unlocked — first user PTT is the earliest point we can fetch +
    // decodeAudioData. Idempotent + non-blocking; later swaps play
    // instantly. Failure is logged inside playback and ignored — earcon
    // is UX polish, not load-bearing.
    void playback.preloadPersonaSwap();
    // A quick re-press: the previous press's release must reach the server
    // before this press's start.
    await pttStopPendingRef.current;
    playback.stop();
    switch (ws.appState) {
      case "CONVERSING":
        activatePtt();
        break;
      case "IDLE":
        setPttPendingStart(true);
        pttPendingRef.current = true;
        setPttHeld(true);
        pttHeldRef.current = true;
        ws.wakeWord();
        break;
      case "CONNECTING":
        setPttPendingStart(true);
        pttPendingRef.current = true;
        setPttHeld(true);
        pttHeldRef.current = true;
        break;
    }
  }, [ws, activatePtt]);

  const releasePtt = useCallback(() => {
    fingerDownRef.current = false;
    if (!pttHeldRef.current && !pttPendingRef.current) return;
    if (pttPendingRef.current && !mic.active) {
      setPttPendingStart(false);
      pttPendingRef.current = false;
      setPttHeld(false);
      pttHeldRef.current = false;
      mic.scheduleIdle(MIC_LINGER_MS, "linger_elapsed");
      return;
    }
    mic.active = false;
    setPttHeld(false);
    pttHeldRef.current = false;
    if (ws.inputMode === "skill_continuous") {
      ws.pttStop();
      return;
    }
    // The mic may still hold the end of the last word (natively up to one
    // 100 ms block): release the turn only once that has been sent.
    // Never rejects: the next press awaits it.
    pttStopPendingRef.current = mic
      .finish()
      .then(() => ws.pttStop())
      .catch(() => undefined);
    mic.scheduleIdle(MIC_LINGER_MS, "linger_elapsed");
  }, [ws]);

  // ── Audio unlock on every gesture ───────────────────────────────────────
  // On touch screens WebKit treats only a finger LIFT as a user gesture, so
  // a hold-to-talk press can never start audio by itself. Every lift, click
  // or key unlocks both contexts and (first time per visit) acquires the
  // mic, so by the next press everything is already running. Capture phase
  // so it runs before any handler that might stop propagation.
  useEffect(() => {
    const unlock = () => {
      void playback.unlock();
      mic.prime();
      // A call (skill_continuous) that started before the mic could be
      // acquired (no gesture yet, or iOS ended the track in background)
      // gets its mic on the first tap.
      if (visibilityDepsRef.current.inputMode === "skill_continuous") {
        ensureCallMic("gesture");
      }
    };
    const opts = { capture: true, passive: true } as const;
    for (const type of ["pointerup", "touchend", "click", "keydown"] as const) {
      document.addEventListener(type, unlock, opts);
    }
    return () => {
      for (const type of [
        "pointerup",
        "touchend",
        "click",
        "keydown",
      ] as const) {
        document.removeEventListener(type, unlock, opts);
      }
    };
  }, []);

  // ── Foreground / background ─────────────────────────────────────────────
  // Hidden: end any held turn and mute the mic. Visible again: let the
  // socket layer replace a connection iOS may have silently killed while
  // frozen. If iOS ended the track meanwhile, `open()` re-acquires it.
  //
  // iOS freezes a home-screen app the moment it leaves the screen, so the
  // "hidden" event is often delivered only on return, right before
  // "visible". Measuring from it reads ~0 ms away. A 1 s heartbeat stops
  // while frozen, so the gap since its last beat is the real absence.
  // Subscribed once; the latest callbacks come through this ref. Deps on
  // `releasePtt` would re-subscribe every render (it closes over `ws`) and
  // reset the heartbeat and `hiddenAt` mid-absence.
  const visibilityDepsRef = useRef({
    releasePtt,
    inputMode: ws.inputMode,
    refresh: ws.refreshAfterForeground,
  });
  visibilityDepsRef.current = {
    releasePtt,
    inputMode: ws.inputMode,
    refresh: ws.refreshAfterForeground,
  };
  useEffect(() => {
    let hiddenAt: number | null = null;
    let lastBeat = Date.now();
    const beat = setInterval(() => {
      lastBeat = Date.now();
    }, 1000);
    const onVisibility = () => {
      const now = Date.now();
      const frozenMs = now - lastBeat;
      lastBeat = now;
      const deps = visibilityDepsRef.current;
      if (document.visibilityState === "hidden") {
        hiddenAt = now - Math.max(0, frozenMs - 1000);
        // No finger can be down on a hidden app; a press still awaiting
        // the mic must not start its turn when we come back.
        fingerDownRef.current = false;
        if (pttHeldRef.current || pttPendingRef.current) deps.releasePtt();
        // Mute, don't release: a released stream makes iOS ask for mic
        // permission again on return and refuses to re-open it from a
        // press. A disabled track with a suspended context keeps the
        // grant without capturing.
        if (deps.inputMode !== "skill_continuous") mic.idle("app_hidden");
      } else {
        const sinceHidden = hiddenAt === null ? 0 : now - hiddenAt;
        hiddenAt = null;
        deps.refresh(Math.max(sinceHidden, frozenMs));
        if (deps.inputMode === "skill_continuous") ensureCallMic("foreground");
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    // Native app: iOS can take the mic mid-call while the app stays on
    // screen (Siri, an alarm, a declined phone call); no visibility change
    // follows, so the plugin says when the mic can be reopened.
    if (mic instanceof NativeCapture) {
      mic.onAvailable = (reason) => {
        if (visibilityDepsRef.current.inputMode === "skill_continuous") {
          ensureCallMic(reason);
        }
      };
    }
    return () => {
      clearInterval(beat);
      document.removeEventListener("visibilitychange", onVisibility);
      if (mic instanceof NativeCapture) mic.onAvailable = null;
    };
  }, []);

  // Pointer events (orb touch/click)
  const handlePointerDown = useCallback(
    (e: React.PointerEvent) => {
      if (activeSheet || tweaksOpen || eventPanelOpen || frontCovered) return;
      if (!booted) return;
      e.preventDefault();
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      void pressPtt();
    },
    [activeSheet, tweaksOpen, eventPanelOpen, frontCovered, booted, pressPtt],
  );

  const handlePointerUp = useCallback(
    (e: React.PointerEvent) => {
      e.preventDefault();
      releasePtt();
    },
    [releasePtt],
  );

  // Window-level pointer release fallback. iOS Safari (especially in PWA
  // standalone) occasionally drops pointer capture mid-press — if that
  // happens, the orb's own onPointerUp won't fire when the user lifts their
  // finger. Listening on the window while PTT is engaged guarantees release.
  useEffect(() => {
    if (!pttHeld && !pttPendingStart) return;
    const release = () => releasePtt();
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", release);
    return () => {
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", release);
    };
  }, [pttHeld, pttPendingStart, releasePtt]);

  // Spacebar
  useEffect(() => {
    const isFormEl = (t: EventTarget | null) => {
      if (!(t instanceof HTMLElement)) return false;
      return (
        ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) ||
        t.isContentEditable
      );
    };
    const down = (e: KeyboardEvent) => {
      if (e.code !== "Space" || e.repeat || isFormEl(e.target)) return;
      if (activeSheet || tweaksOpen || eventPanelOpen || frontCovered) return;
      e.preventDefault();
      void pressPtt();
    };
    const up = (e: KeyboardEvent) => {
      if (e.code !== "Space" || isFormEl(e.target)) return;
      e.preventDefault();
      releasePtt();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [
    activeSheet,
    tweaksOpen,
    eventPanelOpen,
    frontCovered,
    pressPtt,
    releasePtt,
  ]);

  // ── Orb state derivation ──────────────────────────────────────────────────
  const liveOrbState: OrbState = booted
    ? deriveOrbState({
        connected: ws.connected,
        appState: ws.appState,
        inputMode: ws.inputMode,
        modelSpeaking: ws.modelSpeaking,
        activeStream: ws.activeStream !== null,
        thinkingActive: ws.thinkingActive,
        pttHeld,
        pttPendingStart,
      })
    : bootOrbState;

  // Front mode: the orb turns slowly while the person's Huxley wakes up.
  const frontOrbState: OrbState | null =
    booted && (phase?.kind === "waking" || phase?.kind === "connecting")
      ? "thinking"
      : null;
  // Tweaks demo-state override (dev panel only)
  const effectiveOrbState: OrbState =
    tweaks.demoState ?? frontOrbState ?? liveOrbState;

  // ── CSS vars from appearance ───────────────────────────────────────────────
  const eff = { ...appearance, ...tweaks }; // tweaks take precedence for live editing
  const isDark = eff.theme === "dark" || (eff.theme === "auto" && systemDark);
  const bgCss = isDark
    ? "oklch(0.18 0.04 30)"
    : `oklch(${eff.redLight} ${eff.redChroma} ${eff.redHue})`;
  const fgCss = isDark ? "oklch(0.95 0.01 30)" : "oklch(0.985 0.005 50)";

  const fonts = (() => {
    switch (eff.fontPair) {
      case "fraunces":
        return {
          serif: '"Fraunces", Georgia, serif',
          sans: '"Inter Tight", system-ui, sans-serif',
        };
      case "all-sans":
        return {
          serif: '"Inter Tight", system-ui, sans-serif',
          sans: '"Inter Tight", system-ui, sans-serif',
        };
      case "mono":
        return {
          serif: '"JetBrains Mono", monospace',
          sans: '"JetBrains Mono", monospace',
        };
      default:
        return {
          serif: '"Instrument Serif", Georgia, serif',
          sans: '"Inter Tight", system-ui, sans-serif',
        };
    }
  })();

  const cssVars: Record<string, string> = {
    "--hux-bg": bgCss,
    "--hux-fg": fgCss,
    "--hux-fg-dim": "color-mix(in oklab, var(--hux-fg) 65%, transparent)",
    "--hux-fg-line": "color-mix(in oklab, var(--hux-fg) 22%, transparent)",
    "--hux-fg-faint": "color-mix(in oklab, var(--hux-fg) 10%, transparent)",
    "--hux-serif": fonts.serif,
    "--hux-sans": fonts.sans,
    "--hux-mono": '"JetBrains Mono", "SF Mono", monospace',
  };
  // Apply the theme vars to :root so html itself can paint the background —
  // `position: fixed` on .hux-root gets clipped out of the iOS PWA safe-area
  // strip, so painting from html guarantees the gradient reaches under the
  // Dynamic Island / notch.
  useEffect(() => {
    const el = document.documentElement;
    for (const [k, v] of Object.entries(cssVars)) el.style.setProperty(k, v);
  }, [cssVars]);

  // ── Clock ─────────────────────────────────────────────────────────────────
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(id);
  }, []);
  const timeStr = now.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });

  // ── Status label ─────────────────────────────────────────────────────────
  // "playing" shows the stream's label if the server provided one.
  // "live" (active claim — call) shows the claim's title localized via
  // `call.talkingWith` — e.g. "Hablando con Mario" / "Talking with Mario".
  const liveLabel =
    effectiveOrbState === "live" && ws.activeClaimTitle
      ? t("call.talkingWith", { who: ws.activeClaimTitle })
      : null;
  const statusLabel =
    liveLabel ??
    (effectiveOrbState === "playing" && ws.activeStream?.label
      ? ws.activeStream.label
      : t(`orbStatus.${effectiveOrbState}`));

  // ── Connection display ────────────────────────────────────────────────────
  const deviceHost = (() => {
    const raw =
      (ws.activeUrl ?? "")
        .replace(/^wss?:\/\//, "")
        .replace(/\/.*$/, "")
        .replace(/:\d+$/, "") || "localhost";
    // Show the first DNS label only; full URL is in the tooltip/device sheet.
    const first = raw.split(".")[0];
    return first || raw;
  })();
  const connLabel = ws.connected ? deviceHost : t("header.connRetrying");

  // ── Persona switch ────────────────────────────────────────────────────────
  // T1.13: tap the picker → play the swap earcon → close current WS →
  // reopen with the new `?persona=<name>` against the same URL. The
  // server's swap algorithm (build-new → start → atomic ref-swap →
  // background teardown of old) runs as part of the new connection's
  // handshake. The earcon bridges the brief silence; status text +
  // chip update on hello arrival confirm the swap landed.
  // Front mode: the pick is the person's (every device follows), saved by
  // the front first; the reconnect then lands on it.
  const handlePersonaPick = useCallback(
    (name: string) => {
      if (!isFront) {
        playback.playPersonaSwap();
        ws.selectPersona(name);
        setActiveSheet(null);
        return;
      }
      const seq = ++personaPickSeq.current;
      setPersonaPick("saving");
      void postPersona(name).then((kept) => {
        const current = seq === personaPickSeq.current;
        if (kept === null) {
          ws.sendClientEvent("front.persona_failed", { persona: name });
          if (current) setPersonaPick("failed");
          return;
        }
        // Saved: the reconnect lands on it, whatever the sheet did meanwhile.
        playback.playPersonaSwap();
        ws.selectPersona(kept);
        if (!current) return;
        setPersonaPick(null);
        setActiveSheet(null);
      });
    },
    [ws, isFront],
  );
  const triesShown = isFront && !triesHidden.includes(selectedPersonaId);
  const setTriesShown = useCallback((persona: string, shown: boolean) => {
    setTriesHidden((prev) => {
      const next = prev.filter((p) => p !== persona);
      if (!shown) next.push(persona);
      frontStore.setTriesHidden(next);
      return next;
    });
  }, []);

  // ── Orb scale when transcript is open ────────────────────────────────────
  const orbScale = transcriptOpen ? 0.62 : 1;

  return (
    <div className="hux-root">
      <div className="hux-stage" ref={stageRef}>
        {/* Top chrome */}
        <header className="hux-topbar">
          <button
            className="hux-chip"
            onClick={() => setActiveSheet("sessions")}
          >
            <span className="hux-chip-dot" /> {t("header.sessions")}
          </button>
          <div className="hux-brand">
            <div className="hux-wordmark">huxley</div>
          </div>
          <button
            className="hux-chip"
            onClick={() =>
              setActiveSheet(isFront ? "front-personas" : "device")
            }
          >
            {selectedPersonaLabel}
            <span className="hux-chip-arrow">{"\u203a"}</span>
          </button>
        </header>
        <div
          className="hux-subbar"
          title={isFront ? undefined : (ws.activeUrl ?? undefined)}
        >
          <span className={`hux-conn-dot ${ws.connected ? "on" : "off"}`} />
          {/* The server's host is a workbench detail; testers get the dot. */}
          {!isFront && (
            <>
              <span className="hux-conn-host">{connLabel}</span>
              <span className="hux-conn-sep">{"\u00b7"}</span>
            </>
          )}
          <span className="hux-conn-time">{timeStr}</span>
        </div>
        {front && (
          <>
            <nav className="hux-front-links">
              <button
                className={`hux-front-link${triesShown ? " on" : ""}`}
                aria-pressed={triesShown}
                onClick={() => setTriesShown(selectedPersonaId, !triesShown)}
              >
                {t("front.links.tryThis")}
              </button>
              {front.manageSkills && (
                <button
                  className="hux-front-link"
                  onClick={() => setActiveSheet("skills")}
                >
                  {t("front.links.skills")}
                </button>
              )}
              <button
                className="hux-front-link"
                onClick={() => setActiveSheet("front-about")}
              >
                {t("front.links.about")}
              </button>
              <button
                className="hux-front-link"
                onClick={() => setActiveSheet("front-feedback")}
              >
                {t("front.links.report")}
              </button>
            </nav>
            {allowanceNote && (
              <div className="hux-front-allowance" role="status">
                {t(
                  allowanceNote === "today"
                    ? "front.allowanceToday"
                    : "front.allowanceTotal",
                )}
              </div>
            )}
            {triesShown && (
              <TryCards
                persona={selectedPersonaId}
                onHide={() => setTriesShown(selectedPersonaId, false)}
              />
            )}
          </>
        )}

        {/* Orb hero */}
        <main className="hux-hero">
          <div
            className="hux-orb-wrap"
            style={{
              transform: `scale(${orbScale})`,
              transition: "transform 700ms cubic-bezier(.22,.9,.27,1)",
            }}
          >
            <Orb
              state={effectiveOrbState}
              size={320}
              color={fgCss}
              expressiveness={eff.expressiveness}
              pressed={pttHeld || effectiveOrbState === "listening"}
              onPointerDown={handlePointerDown}
              onPointerUp={handlePointerUp}
              getPlaybackBands={() => playback.getFrequencyData(32)}
              isPrerollDone={() => prerollDoneRef.current}
            />
          </div>

          {phase !== null &&
          phase.kind !== "invite" &&
          phase.kind !== "over_quota" ? (
            <FrontStatusBlock
              key={`front-${phase.kind}`}
              phase={phase}
              onRetry={ws.retryNow}
            />
          ) : (
            <div className="hux-status" key={effectiveOrbState}>
              <div className="hux-status-line">{statusLabel}</div>
              {/* T1.16: when the server says session_ready=false, the
                "Hold to talk" hint is a lie. Show the server's
                session_error (or a generic "not ready" fallback)
                instead, so the user sees a real reason rather than
                pressing PTT and getting silence. */}
              {effectiveOrbState === "idle" &&
                booted &&
                (ws.sessionReady ? (
                  ws.problem === null ? (
                    <div className="hux-hint">{t("orbHint")}</div>
                  ) : (
                    // OpenAI refuses: a press gets no answer, so say why.
                    <div
                      className="hux-hint"
                      role="alert"
                      style={{ color: "var(--hux-fg)", opacity: 0.9 }}
                    >
                      <WithCommand
                        text={t(
                          isFront && !front.manageSkills
                            ? "problem.guest"
                            : `problem.${ws.problem}`,
                        )}
                        command="huxley-users key"
                      />
                    </div>
                  )
                ) : (
                  <div
                    className="hux-hint"
                    style={{ color: "var(--hux-fg)", opacity: 0.9 }}
                  >
                    {ws.sessionError ?? t("orbStatus.notReady")}
                  </div>
                ))}
              {micError && (
                <div
                  className="hux-hint"
                  style={{ color: "var(--hux-fg)", opacity: 0.9 }}
                >
                  {micError}
                </div>
              )}
            </div>
          )}
        </main>

        {/* Transcript drawer */}
        <TranscriptDrawer
          messages={ws.transcript}
          partial={null}
          expanded={transcriptOpen}
          onToggle={() => setTranscriptOpen((v) => !v)}
        />

        {/* Sheets */}
        {activeSheet === "sessions" && (
          <SessionsSheet
            onClose={() => setActiveSheet(null)}
            sessions={ws.sessionsList}
            onPick={(id) => {
              setActiveSessionId(id);
              setActiveSheet("session-detail");
            }}
            onMount={ws.listSessions}
            sheetClassName={sheetClass}
          />
        )}
        {activeSheet === "session-detail" && activeSessionId !== null && (
          <SessionDetailSheet
            onClose={() => {
              setActiveSheet("sessions");
              setActiveSessionId(null);
            }}
            sessionId={activeSessionId}
            detail={ws.sessionDetail}
            onMount={() => ws.getSession(activeSessionId)}
            onDelete={() => {
              ws.deleteSession(activeSessionId);
              setActiveSheet("sessions");
              setActiveSessionId(null);
            }}
            sheetClassName={sheetClass}
          />
        )}
        {!isFront && activeSheet === "device" && (
          <DeviceSheet
            onClose={() => setActiveSheet(null)}
            device={{
              connected: ws.connected,
              url: ws.activeUrl ?? "localhost:8765",
              persona: selectedPersonaId,
              personas,
            }}
            onPersonaPick={handlePersonaPick}
            personaPickerDisabled={
              ws.activeClaimId !== null || ws.activeStream !== null
            }
            language={language}
            supportedLanguages={SUPPORTED_LANGUAGES}
            onLanguagePick={handleLanguagePick}
            appearance={appearance}
            onAppearance={(patch) => {
              patchAppearance(patch as Partial<Appearance>);
              setTweaks((tw) => ({ ...tw, ...patch }));
            }}
            onReload={() => ws.sendClientEvent("ui.reload_skills")}
            onRestart={() => ws.restartServer()}
            onViewLogs={() => setActiveSheet("logs")}
            skillsState={ws.skillsState}
            onRequestSkillsState={ws.requestSkillsState}
            onOpenSkills={() => setActiveSheet("skills")}
            sheetClassName={sheetClass}
          />
        )}
        {(!front || front.manageSkills) && activeSheet === "skills" && (
          <SkillsSheet
            skillsState={ws.skillsState}
            // Installing a package runs code on the server: never from here.
            installedOnly={isFront}
            marketplaceState={ws.marketplaceState}
            onClose={() => setActiveSheet(isFront ? null : "device")}
            onPickSkill={(skill) => {
              setActiveSkillName(skill.name);
              setActiveSheet("skill-config");
            }}
            onPickMarketplaceSkill={(entry) => {
              // Phase D — install flow. Tapping a card opens a
              // confirmation modal (handled below); from there the
              // user can read the upstream README link, then click
              // Install. The install flow goes through `ws.installSkill`
              // which sends the WS frame and tracks state in
              // `ws.installState`.
              if (entry.installed) return; // already installed; nothing to do
              // Match the server's tightened regex exactly (Phase D
              // critic §8): no leading hyphen after the prefix, no
              // double-hyphens at the head. Out-of-sync regexes meant
              // the PWA would optimistically flash "Installing…" for
              // names the server immediately rejected.
              if (!/^huxley-skill-[a-z0-9][a-z0-9-]*$/.test(entry.name)) return;
              setPendingInstall(entry);
            }}
            onRequestSkillsState={ws.requestSkillsState}
            onRequestMarketplace={ws.requestMarketplace}
            sheetClassName={sheetClass}
          />
        )}
        {(!front || front.manageSkills) &&
          activeSheet === "skill-config" &&
          ws.skillsState &&
          activeSkillName !== null &&
          (() => {
            const skill = ws.skillsState.skills.find(
              (s) => s.name === activeSkillName,
            );
            if (!skill) {
              // Skill vanished mid-flight (e.g. uninstalled in Phase D).
              // Drop back to the SkillsSheet rather than render stale.
              setActiveSheet("skills");
              setActiveSkillName(null);
              return null;
            }
            return (
              <SkillConfigSheet
                skill={skill}
                onClose={() => {
                  setActiveSheet("skills");
                  setActiveSkillName(null);
                }}
                onSetEnabled={ws.setSkillEnabled}
                onSetConfig={ws.setSkillConfig}
                onSetSecret={ws.setSkillSecret}
                onDeleteSecret={ws.deleteSkillSecret}
                writesDisabled={
                  ws.activeClaimId !== null || ws.activeStream !== null
                }
                writesDisabledHint={t("skills.writesDisabledHint")}
                sheetClassName={sheetClass}
                plain={isFront}
              />
            );
          })()}
        {!isFront && activeSheet === "logs" && (
          <LogsSheet
            onClose={() => setActiveSheet(null)}
            statusLog={ws.statusLog}
            devEvents={ws.devEvents}
            onClear={ws.clearLog}
            sheetClassName={sheetClass}
          />
        )}
        {front && activeSheet === "front-personas" && (
          <PersonaSheet
            personas={front.personas}
            current={selectedPersonaId}
            onPick={handlePersonaPick}
            onClose={() => {
              personaPickSeq.current += 1;
              setPersonaPick(null);
              setActiveSheet(null);
            }}
            disabled={ws.activeClaimId !== null || ws.activeStream !== null}
            saving={personaPick === "saving"}
            failed={personaPick === "failed"}
            sheetClassName={sheetClass}
          />
        )}
        {front && activeSheet === "front-about" && (
          <AboutSheet
            name={frontName}
            onRenamed={setFrontName}
            privacyUrl={front.privacy_url}
            onClose={() => setActiveSheet(null)}
            sheetClassName={sheetClass}
          />
        )}
        {front && activeSheet === "front-feedback" && (
          <FeedbackSheet
            persona={selectedPersonaId}
            getTurnId={() => ws.lastTurnId}
            onClose={() => setActiveSheet(null)}
            sheetClassName={sheetClass}
          />
        )}
      </div>

      {/* Front mode full-screen pages, over everything else. */}
      {isFront && phase?.kind === "invite" && (
        <InviteOnlyScreen message={phase.message} />
      )}
      {isFront && phase?.kind === "over_quota" && (
        <OverQuotaScreen message={phase.message} />
      )}
      {front &&
        !welcomed &&
        phase?.kind !== "invite" &&
        phase?.kind !== "over_quota" && (
          <WelcomeScreen
            name={front.person.name}
            onStart={() => {
              frontStore.setWelcomed();
              setWelcomed(true);
            }}
          />
        )}

      {/* Tweaks panel (dev) */}
      {!isFront && tweaksOpen && (
        <TweaksPanel
          tweaks={tweaks}
          onChange={(patch) => setTweaks((t) => ({ ...t, ...patch }))}
          onClose={() => setTweaksOpen(false)}
        />
      )}

      {/* Client-event dev panel (Shift+E). Fires arbitrary
          client_event messages — useful for testing skill subscriptions
          registered via ctx.subscribe_client_event. Incoming server_event
          messages already surface in the existing dev-event log via
          useWs.ts's `server_event:<key>` push. */}
      {!isFront && eventPanelOpen && (
        <ClientEventPanel
          onClose={() => setEventPanelOpen(false)}
          onSend={(event, data) => {
            ws.sendClientEvent(event, data);
            setEventPanelOpen(false);
          }}
        />
      )}

      {/* T1.21 — diagnostic panel. Ctrl+Shift+\ toggles, ?diag=1 auto-
          opens. Renders on top of everything (zIndex 9999) so it's
          never covered by an active sheet. */}
      {!isFront && (
        <DiagnosticPanel
          ws={ws}
          open={diagOpen}
          onClose={() => setDiagOpen(false)}
        />
      )}

      {/* Marketplace v2 Phase D — install flow overlays. Sit on top of
          every sheet at zIndex 100 so they're never visually covered. */}
      {!isFront && pendingInstall !== null && ws.installState === null && (
        <InstallConfirmModal
          entry={pendingInstall}
          onConfirm={() => {
            ws.installSkill(pendingInstall.name);
            setPendingInstall(null);
          }}
          onCancel={() => setPendingInstall(null)}
        />
      )}
      {!isFront && ws.installState !== null && (
        <InstallProgressOverlay
          state={ws.installState}
          connected={ws.connected}
          onDismiss={ws.clearInstallState}
        />
      )}
    </div>
  );
}

// ── Marketplace v2 Phase D — install confirmation modal ──────────────────

interface InstallConfirmModalProps {
  entry: import("./types.js").MarketplaceEntry;
  onConfirm: () => void;
  onCancel: () => void;
}

function InstallConfirmModal({
  entry,
  onConfirm,
  onCancel,
}: InstallConfirmModalProps) {
  const { t } = useTranslation();
  // Esc to dismiss — Phase D post-impl critic §12. Skipped on the
  // progress overlay (intentional; install in flight isn't cancelable).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="install-confirm-title"
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 100,
        background: "rgba(0,0,0,0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
      }}
      onClick={onCancel}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "var(--hux-bg)",
          color: "var(--hux-fg)",
          border: "1px solid var(--hux-fg-line)",
          borderRadius: 14,
          padding: "28px 28px 20px",
          maxWidth: 480,
          width: "100%",
          fontFamily: "var(--hux-sans)",
          fontSize: 15,
          lineHeight: 1.4,
          boxShadow: "0 12px 48px rgba(0,0,0,0.4)",
        }}
      >
        <h3
          id="install-confirm-title"
          style={{
            fontFamily: "var(--hux-serif)",
            fontWeight: 400,
            fontSize: 26,
            lineHeight: 1.1,
            margin: "0 0 8px",
          }}
        >
          {t("install.confirmTitle", "Install {{name}}?").replace(
            "{{name}}",
            entry.display_name ?? entry.name,
          )}
        </h3>
        <p style={{ margin: "0 0 16px", color: "var(--hux-fg-dim)" }}>
          {entry.tagline ?? t("install.noTagline", "No description provided.")}
        </p>
        <p
          style={{
            margin: "0 0 16px",
            fontSize: 13,
            color: "var(--hux-fg-dim)",
            lineHeight: 1.5,
          }}
        >
          {t(
            "install.warning",
            "This will run `uv add {{pkg}}` and restart the server. Any active call or stream is preserved (mid-call installs are blocked).",
          ).replace("{{pkg}}", entry.name)}
        </p>
        <div
          style={{
            display: "flex",
            gap: 10,
            justifyContent: "flex-end",
            marginTop: 24,
          }}
        >
          <button
            style={{
              background: "transparent",
              border: "1px solid var(--hux-fg-line)",
              color: "var(--hux-fg)",
              padding: "8px 16px",
              borderRadius: 999,
              fontFamily: "var(--hux-sans)",
              fontSize: 13,
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              cursor: "pointer",
            }}
            onClick={onCancel}
          >
            {t("install.cancel", "Cancel")}
          </button>
          <button
            style={{
              background: "var(--hux-fg)",
              border: "1px solid var(--hux-fg)",
              color: "var(--hux-bg)",
              padding: "8px 18px",
              borderRadius: 999,
              fontFamily: "var(--hux-sans)",
              fontSize: 13,
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              cursor: "pointer",
              fontWeight: 600,
            }}
            onClick={onConfirm}
          >
            {t("install.install", "Install")}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Marketplace v2 Phase D — install progress overlay ───────────────────

interface InstallProgressOverlayProps {
  state: import("./types.js").InstallUIState;
  connected: boolean;
  onDismiss: () => void;
}

function InstallProgressOverlay({
  state,
  connected,
  onDismiss,
}: InstallProgressOverlayProps) {
  const { t } = useTranslation();
  // Force re-render every second so the elapsed counter ticks.
  // Phase D post-impl critic §7. Only when `running` — other states
  // are terminal-ish and don't need the tick.
  const [, setTick] = useState(0);
  useEffect(() => {
    if (state.status !== "running") return undefined;
    const id = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [state.status]);

  // Watchdog for the post-execv reconnect window. If the server
  // fails to come back up (broken venv, launchd respawn loop), the
  // PWA would otherwise sit on "Restarting…" forever. After 30s we
  // surface a recoverable error state. Phase D post-impl critic §4.
  const [restartTimedOut, setRestartTimedOut] = useState(false);
  useEffect(() => {
    if (state.status !== "success-restarting") {
      setRestartTimedOut(false);
      return undefined;
    }
    if (connected) return undefined; // reconnected; no watchdog needed
    const id = setTimeout(() => setRestartTimedOut(true), 30_000);
    return () => clearTimeout(id);
  }, [state.status, connected]);

  // Status copy varies by phase. The "success-restarting + !connected"
  // state is the post-execv reconnect window.
  let title: string;
  let body: string;
  let canDismiss = false;
  if (restartTimedOut) {
    title = t("install.restartTimedOutTitle", "Server didn't come back");
    body = t(
      "install.restartTimedOutBody",
      "The install completed but the server hasn't responded in 30 seconds. Check the server log (~/Library/Logs/Huxley/huxley.log) — the new skill may have a broken setup.",
    );
    canDismiss = true;
  } else if (state.status === "starting" || state.status === "running") {
    title = t("install.installing", "Installing {{pkg}}…").replace(
      "{{pkg}}",
      state.package,
    );
    body = t(
      "install.installingBody",
      "Running `uv add`. This may take a minute on first install (C-extension wheels build from source on slower machines).",
    );
  } else if (state.status === "success-restarting") {
    title = connected
      ? t("install.installedTitle", "Installed ✓")
      : t("install.restartingTitle", "Restarting server…");
    body = connected
      ? t(
          "install.installedBody",
          "{{pkg}} is now available. Open the Skills tab to enable it on this persona.",
        ).replace("{{pkg}}", state.package)
      : t(
          "install.restartingBody",
          "The server is replacing itself with a fresh interpreter so the new skill's entry point is visible. ~5 seconds.",
        );
    canDismiss = connected;
  } else {
    // error
    title = t("install.errorTitle", "Install failed");
    body = state.error_message
      ? state.error_message
      : t(
          "install.errorGeneric",
          "uv add returned an error. Check the server log.",
        );
    canDismiss = true;
  }
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-live="polite"
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 100,
        background: "rgba(0,0,0,0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
      }}
    >
      <div
        style={{
          background: "var(--hux-bg)",
          color: "var(--hux-fg)",
          border: "1px solid var(--hux-fg-line)",
          borderRadius: 14,
          padding: "28px 28px 20px",
          maxWidth: 480,
          width: "100%",
          fontFamily: "var(--hux-sans)",
          fontSize: 15,
          lineHeight: 1.4,
          boxShadow: "0 12px 48px rgba(0,0,0,0.4)",
        }}
      >
        <h3
          style={{
            fontFamily: "var(--hux-serif)",
            fontWeight: 400,
            fontSize: 26,
            lineHeight: 1.1,
            margin: "0 0 12px",
          }}
        >
          {title}
        </h3>
        <p style={{ margin: "0 0 8px", color: "var(--hux-fg-dim)" }}>{body}</p>
        {state.status === "running" && (
          <div
            style={{
              fontSize: 12,
              color: "var(--hux-fg-dim)",
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {Math.floor((Date.now() - state.started_at_ms) / 1000)}s
          </div>
        )}
        {canDismiss && (
          <div
            style={{
              display: "flex",
              justifyContent: "flex-end",
              marginTop: 24,
            }}
          >
            <button
              style={{
                background: "transparent",
                border: "1px solid var(--hux-fg-line)",
                color: "var(--hux-fg)",
                padding: "8px 18px",
                borderRadius: 999,
                fontFamily: "var(--hux-sans)",
                fontSize: 13,
                letterSpacing: "0.06em",
                textTransform: "uppercase",
                cursor: "pointer",
              }}
              onClick={onDismiss}
            >
              {t("install.dismiss", "Done")}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

// A command inside a hint, as it's typed: the hint line is set in
// capitals, and a newcomer typed HUXLEY-USERS KEY on the Pi (T1.69).
function WithCommand({ text, command }: { text: string; command: string }) {
  const at = text.indexOf(command);
  if (at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <code
        style={{
          textTransform: "none",
          letterSpacing: 0,
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
        }}
      >
        {command}
      </code>
      {text.slice(at + command.length)}
    </>
  );
}
