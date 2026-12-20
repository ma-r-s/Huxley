// The phone's answer to `location.wanted` (src/lib/location.ts, T1.77):
// the watch's shape, strings only. Run: bun test (from clients/pwa).

import { describe, expect, test } from "bun:test";
import { answerLocation, canLocate } from "../src/lib/location.ts";

type Success = (pos: GeolocationPosition) => void;
type Failure = (err: GeolocationPositionError) => void;

function geo(answer: (ok: Success, fail: Failure) => void) {
  const asked: PositionOptions[] = [];
  return {
    asked,
    getCurrentPosition(ok: Success, fail?: Failure | null, opts?: PositionOptions) {
      asked.push(opts ?? {});
      answer(ok, fail ?? (() => {}));
    },
  };
}

const error = (code: number) =>
  ({ code, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3, message: "" }) as
    GeolocationPositionError;

describe("location", () => {
  test("a fix is sent as the watch sends it", () => {
    const sent: Record<string, string>[] = [];
    const g = geo((ok) =>
      ok({
        timestamp: 1_000,
        coords: { latitude: 10.5, longitude: -70.25, accuracy: 12.4 },
      } as GeolocationPosition),
    );
    answerLocation("a1", (d) => sent.push(d), g, () => 1_250);
    expect(sent).toEqual([
      { id: "a1", lat: "10.5", lng: "-70.25", accuracy_m: "12", age_ms: "250" },
    ]);
    expect(g.asked[0]?.timeout).toBeLessThan(10_000); // before the server gives up
  });

  test("denied and no fix", () => {
    const sent: Record<string, string>[] = [];
    answerLocation("a2", (d) => sent.push(d), geo((_, fail) => fail(error(1))));
    answerLocation("a3", (d) => sent.push(d), geo((_, fail) => fail(error(3))));
    expect(sent).toEqual([
      { id: "a2", error: "denied" },
      { id: "a3", error: "no_fix" },
    ]);
  });

  test("only a secure browser page with the API says it can", () => {
    const g = geo(() => {});
    expect(canLocate(false, true, g)).toBe(true);
    expect(canLocate(true, true, g)).toBe(false); // the native shell
    expect(canLocate(false, false, g)).toBe(false); // http
    expect(canLocate(false, true, undefined)).toBe(false);
  });
});
