// The phone answers `location.wanted` as the watch does (T1.77,
// docs/protocol.md): `client_event location {id, lat, lng, accuracy_m,
// age_ms}` (strings) or `{id, error: "denied" | "no_fix"}`. The position
// is looked up only when the server asks (the rides skill, pricing a
// ride), never kept here.

type Geo = Pick<Geolocation, "getCurrentPosition">;

// The server waits 10 s for an answer (rides' _LOCATE_S); give up first.
const WAIT_MS = 7000;

/** A browser that can look itself up: secure page, the Geolocation API,
 *  and not the native shell (its Info.plist has no location key yet). */
export function canLocate(
  native: boolean,
  secure: boolean = globalThis.isSecureContext ?? false,
  geo: Geo | undefined = globalThis.navigator?.geolocation,
): boolean {
  return !native && secure && geo !== undefined;
}

/** Look up the position once and hand the answer to `send`. */
export function answerLocation(
  id: string,
  send: (data: Record<string, string>) => void,
  geo: Geo = navigator.geolocation,
  now: () => number = Date.now,
): void {
  geo.getCurrentPosition(
    (pos) =>
      send({
        id,
        lat: String(pos.coords.latitude),
        lng: String(pos.coords.longitude),
        accuracy_m: String(Math.round(pos.coords.accuracy)),
        age_ms: String(Math.max(0, Math.round(now() - pos.timestamp))),
      }),
    (err) =>
      send({ id, error: err.code === err.PERMISSION_DENIED ? "denied" : "no_fix" }),
    { enableHighAccuracy: true, timeout: WAIT_MS, maximumAge: 60_000 },
  );
}
