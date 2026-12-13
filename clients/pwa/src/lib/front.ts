// Front mode: this app as served by huxley-front to
// invited people. The front signs people in with a personal link (an
// HttpOnly cookie the app never sees), starts that person's own Huxley on
// demand and proxies `/ws` to it.
//
// The front marks the index.html it serves with <meta name="huxley-front">.
// Without it (Vite dev server, Tailscale, the Capacitor shell) the app is
// the developer workbench, exactly as before, and never asks `/api/me`.
// With it (or `?front=1`, to develop front mode under Vite), `GET /api/me`:
//
//   200 + JSON  front, signed in
//   401         front, signed out (no socket is opened)
//   anything    retried (bad cellular), then "can't reach"; never the
//   else        workbench
//
// On the socket the front adds one message type, `front`, and four close
// codes (FRONT_CLOSE). The contract lives with the front (server/front).

export interface FrontAllowance {
  today_usd: number;
  daily_usd: number;
  total_usd: number;
  total_limit_usd: number;
}

export interface FrontPersona {
  name: string;
  label: string;
  blurb: string;
}

export interface FrontMe {
  person: { id: string; name: string };
  allowance: FrontAllowance;
  personas: FrontPersona[];
  // Theirs, on every device: the front picks it at connect, whatever the
  // app asks for. Changed with postPersona.
  persona: string;
  // On their own server (T1.69): the app shows Skills, and the front lets
  // the skill messages through.
  manageSkills: boolean;
  timezone: string | null;
  privacy_url: string;
}

export type FrontDetection =
  | { kind: "workbench" }
  | { kind: "signed_out" }
  | { kind: "unreachable" }
  | { kind: "front"; me: FrontMe };

/**
 * True when huxley-front served this page (it adds the meta tag), or the
 * URL carries `?front=1` (front mode under the Vite dev server).
 */
export function servedByFront(): boolean {
  if (typeof document === "undefined") return false;
  if (document.querySelector('meta[name="huxley-front"]') !== null) return true;
  return new URLSearchParams(location.search).get("front") === "1";
}

/** Waits before each retry of `/api/me` on a page the front served. */
export const ME_RETRY_DELAYS_MS = [1_500, 3_000];

// States of the `front` message: {type: "front", state, message?, allowance?}.
export type FrontState =
  | "waking"
  | "ready"
  | "allowance"
  | "over_quota"
  | "revoked"
  | "no_session"
  | "busy"
  | "error";

export interface FrontMessage {
  type: "front";
  state: FrontState;
  message?: string;
  allowance?: FrontAllowance;
}

// Close codes the front uses. NO_ACCESS and OVER_QUOTA end the session for
// good (no auto-reconnect); BUSY and ERROR retry after FRONT_RETRY_MS.
export const FRONT_CLOSE = {
  NO_ACCESS: 4401, // revoked, no_session
  OVER_QUOTA: 4402,
  BUSY: 4403,
  ERROR: 4500,
} as const;
export const FRONT_RETRY_MS = 15_000;

// The front repeats `waking` every 2 s until the person's Huxley says
// hello. Once a front message has arrived on a socket, the hello watchdog
// waits this long after each one; the front's own 25 s WebSocket
// heartbeat covers liveness, this only catches a wedge.
export const FRONT_ALIVE_WATCHDOG_MS = 15_000;

// Reconnect waits in front mode after a socket that closed before its
// hello (the front down, or refused at the edge and read as 1006): 2, 4,
// 8, 16, then 30 s each. Back to the first after a hello.
export const FRONT_RECONNECT_BACKOFF_MS = [2_000, 4_000, 8_000, 16_000, 30_000];

// iOS returns from the background with new WebSockets stuck in CONNECTING
// (a WebKit bug). A socket still connecting after this long, once the page
// is visible again, is replaced by a page reload.
export const STUCK_CONNECTING_MS = 6_000;

// iOS browser only (Safari or a home-screen web app; the Capacitor shell
// records through the native plugin and is not affected): reported on iOS
// 27.2 that with echoCancellation off, an open mic routes playback to the
// earpiece, so replies are nearly silent at arm's length; with it on,
// playback stays on the loudspeaker. Everywhere else the mic keeps the raw
// constraints (echoCancellation off). Each page logs which it used as the
// `front.mic_constraints` client_event.
export const IOS_BROWSER_MIC_ECHO_CANCELLATION = true;

// The share of a daily or total allowance past which the app says so.
export const ALLOWANCE_WARN_RATIO = 0.8;

const ME_TIMEOUT_MS = 6_000;
const POST_TIMEOUT_MS = 8_000;

type FetchFn = (input: string, init?: RequestInit) => Promise<Response>;

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

export function parseAllowance(v: unknown): FrontAllowance | null {
  if (!isObj(v)) return null;
  return {
    today_usd: num(v.today_usd),
    daily_usd: num(v.daily_usd),
    total_usd: num(v.total_usd),
    total_limit_usd: num(v.total_limit_usd),
  };
}

/** The `/api/me` body, or null when it isn't the front's shape. */
export function parseMe(body: unknown): FrontMe | null {
  if (!isObj(body) || !isObj(body.person)) return null;
  const { id, name } = body.person;
  if (typeof name !== "string") return null;
  const personas: FrontPersona[] = Array.isArray(body.personas)
    ? body.personas.flatMap((p) =>
        isObj(p) && typeof p.name === "string" && p.name !== ""
          ? [
              {
                name: p.name,
                label: typeof p.label === "string" ? p.label : p.name,
                blurb: typeof p.blurb === "string" ? p.blurb : "",
              },
            ]
          : [],
      )
    : [];
  // `default_persona`: a front from before a persona was the person's.
  const theirs = [body.persona, body.default_persona].find(
    (p): p is string => typeof p === "string" && p !== "",
  );
  const persona = theirs ?? personas[0]?.name ?? "";
  return {
    person: { id: typeof id === "string" ? id : "", name },
    allowance: parseAllowance(body.allowance) ?? {
      today_usd: 0,
      daily_usd: 0,
      total_usd: 0,
      total_limit_usd: 0,
    },
    personas,
    persona,
    manageSkills: body.manage_skills === true,
    timezone:
      typeof body.timezone === "string" && body.timezone !== ""
        ? body.timezone
        : null,
    privacy_url:
      typeof body.privacy_url === "string" && body.privacy_url !== ""
        ? body.privacy_url
        : "/privacy",
  };
}

function withTimeout(
  fetchFn: FetchFn,
  url: string,
  init: RequestInit,
  ms: number,
): Promise<Response> {
  const ctrl =
    typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = setTimeout(() => ctrl?.abort(), ms);
  return fetchFn(url, { ...init, signal: ctrl?.signal }).finally(() =>
    clearTimeout(timer),
  );
}

export function browserTimezone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch {
    return null;
  }
}

/** Tell the front the phone's time zone (first visit). Never throws. */
export async function postTimezone(
  timezone: string,
  fetchFn: FetchFn = fetch,
): Promise<boolean> {
  try {
    const res = await withTimeout(
      fetchFn,
      "/api/me/timezone",
      {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ timezone }),
      },
      POST_TIMEOUT_MS,
    );
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * What Huxley calls them. Their Huxley restarts to learn it (the socket
 * drops and comes back). The name the front kept, or null. Never throws.
 */
export async function postName(
  name: string,
  fetchFn: FetchFn = fetch,
): Promise<string | null> {
  try {
    const res = await withTimeout(
      fetchFn,
      "/api/me/name",
      {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      },
      POST_TIMEOUT_MS,
    );
    if (!res.ok) return null;
    const body: unknown = await res.json();
    return isObj(body) && typeof body.name === "string" ? body.name : null;
  } catch {
    return null;
  }
}

/**
 * Their persona, on every device of theirs (the socket then reconnects
 * to get it). The persona the front kept, or null. Never throws.
 */
export async function postPersona(
  persona: string,
  fetchFn: FetchFn = fetch,
): Promise<string | null> {
  try {
    const res = await withTimeout(
      fetchFn,
      "/api/me/persona",
      {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ persona }),
      },
      POST_TIMEOUT_MS,
    );
    if (!res.ok) return null;
    const body: unknown = await res.json();
    return isObj(body) && typeof body.persona === "string"
      ? body.persona
      : null;
  } catch {
    return null;
  }
}

/**
 * Which world the app is in; see the header. Never throws. A page the
 * front didn't serve is the workbench without a request.
 */
export async function runDetection(
  fetchFn: FetchFn = fetch,
  served: boolean = servedByFront(),
  delaysMs: readonly number[] = ME_RETRY_DELAYS_MS,
): Promise<FrontDetection> {
  if (!served) return { kind: "workbench" };
  // Served by the front: a failure is the network, not another world.
  let got = await fetchMe(fetchFn);
  for (const wait of delaysMs) {
    if (got !== null) break;
    await new Promise((r) => setTimeout(r, wait));
    got = await fetchMe(fetchFn);
  }
  if (got === "signed_out") return { kind: "signed_out" };
  if (got === null) return { kind: "unreachable" };
  return { kind: "front", me: got };
}

// The front restarts the person's Huxley when their time zone changes,
// which can take seconds: the app posts it (first visit only) while the
// welcome screen is up, then opens the socket. One POST per page.
let timezonePost: Promise<void> | null = null;
export function ensureTimezone(
  me: FrontMe,
  fetchFn: FetchFn = fetch,
): Promise<void> {
  if (me.timezone !== null) return Promise.resolve();
  timezonePost ??= (async () => {
    const tz = browserTimezone();
    if (tz !== null && (await postTimezone(tz, fetchFn))) me.timezone = tz;
  })();
  return timezonePost;
}

async function fetchMe(
  fetchFn: FetchFn,
): Promise<FrontMe | "signed_out" | null> {
  let res: Response;
  try {
    res = await withTimeout(
      fetchFn,
      "/api/me",
      { credentials: "same-origin", headers: { Accept: "application/json" } },
      ME_TIMEOUT_MS,
    );
  } catch {
    return null;
  }
  if (res.status === 401) return "signed_out";
  if (res.status !== 200) return null;
  try {
    return parseMe(await res.json());
  } catch {
    return null; // e.g. a dev server's index.html fallback
  }
}

// One detection per page: StrictMode mounts twice.
let detection: Promise<FrontDetection> | null = null;
export function detectFront(): Promise<FrontDetection> {
  detection ??= runDetection();
  return detection;
}

export interface FeedbackNote {
  note: string;
  persona: string;
  turn_id: string | null;
}

/** "Report a problem". Resolves true when the front took it. */
export async function postFeedback(
  feedback: FeedbackNote,
  fetchFn: FetchFn = fetch,
): Promise<boolean> {
  try {
    const res = await withTimeout(
      fetchFn,
      "/api/feedback",
      {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(feedback),
      },
      POST_TIMEOUT_MS,
    );
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * Which allowance to warn about: the one used the most, once it passes
 * ALLOWANCE_WARN_RATIO. Never shows amounts, only that time is running out.
 */
export function allowanceWarning(
  a: FrontAllowance | null,
): "today" | "total" | null {
  if (a === null) return null;
  const today = a.daily_usd > 0 ? a.today_usd / a.daily_usd : 0;
  const total = a.total_limit_usd > 0 ? a.total_usd / a.total_limit_usd : 0;
  if (Math.max(today, total) < ALLOWANCE_WARN_RATIO) return null;
  return total > today ? "total" : "today";
}

// -- Per-browser memory --

const KEY_WELCOMED = "huxley-front-welcomed";
const KEY_TRIES_HIDDEN = "huxley-front-tries-hidden";
const KEY_RELOAD_NOTE = "huxley-front-reload-note";

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* private mode / quota: forget it */
  }
}

export const frontStore = {
  welcomed: (): boolean => read(KEY_WELCOMED) === "1",
  setWelcomed: (): void => write(KEY_WELCOMED, "1"),
  triesHidden: (): string[] => {
    try {
      const v: unknown = JSON.parse(read(KEY_TRIES_HIDDEN) ?? "[]");
      return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
    } catch {
      return [];
    }
  },
  setTriesHidden: (names: string[]): void =>
    write(KEY_TRIES_HIDDEN, JSON.stringify(names)),
  // Why the page last reloaded itself, sent as a client_event after the
  // next hello (a reload can't log over the socket it is replacing).
  takeReloadNote: (): Record<string, unknown> | null => {
    const raw = read(KEY_RELOAD_NOTE);
    if (raw === null) return null;
    write(KEY_RELOAD_NOTE, null);
    try {
      const v: unknown = JSON.parse(raw);
      return isObj(v) ? v : null;
    } catch {
      return null;
    }
  },
  setReloadNote: (note: Record<string, unknown>): void =>
    write(KEY_RELOAD_NOTE, JSON.stringify(note)),
};
