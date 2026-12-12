// Front mode contract (src/lib/front.ts, components/front/FrontStatus.tsx).
// Run: bun test (from clients/pwa).

import { describe, expect, test } from "bun:test";
import {
  FRONT_CLOSE,
  allowanceWarning,
  ensureTimezone,
  parseMe,
  postName,
  postPersona,
  postTimezone,
  runDetection,
  type FrontMe,
} from "../src/lib/front.ts";
import { frontPhase } from "../src/components/front/FrontStatus.tsx";
import { cardsFor } from "../src/components/front/TryCards.tsx";

const ME = {
  person: { id: "p1", name: "Ada" },
  allowance: {
    today_usd: 0.1,
    daily_usd: 1,
    total_usd: 0.5,
    total_limit_usd: 5,
  },
  personas: [
    { name: "chief", label: "Chief", blurb: "Gets things done." },
    { name: "buddy", label: "Buddy", blurb: "For kids." },
  ],
  persona: "chief",
  timezone: "America/Los_Angeles",
  privacy_url: "/privacy",
};

type Call = { url: string; init?: RequestInit };

function fakeFetch(responses: Record<string, () => Response>) {
  const calls: Call[] = [];
  const fn = async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const make = responses[url];
    if (!make) throw new TypeError("network error");
    return make();
  };
  return { fn, calls };
}

const json =
  (body: unknown, status = 200) =>
  () =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });

describe("runDetection", () => {
  test("not served by the front: the workbench, without a request", async () => {
    const { fn, calls } = fakeFetch({ "/api/me": json(ME) });
    expect((await runDetection(fn, false)).kind).toBe("workbench");
    expect(calls).toHaveLength(0);
  });

  test("200 with the front's body is front mode", async () => {
    const { fn, calls } = fakeFetch({ "/api/me": json(ME) });
    const d = await runDetection(fn, true);
    expect(d.kind).toBe("front");
    if (d.kind !== "front") return;
    expect(d.me.person.name).toBe("Ada");
    expect(d.me.personas.map((p) => p.name)).toEqual(["chief", "buddy"]);
    expect(calls).toHaveLength(1); // detection never posts the timezone
    expect(calls[0].init?.credentials).toBe("same-origin");
  });

  test("401 is signed out", async () => {
    const { fn } = fakeFetch({ "/api/me": json({ error: "no" }, 401) });
    expect((await runDetection(fn, true)).kind).toBe("signed_out");
  });

  test("served: 404, HTML, a foreign JSON shape and network errors are unreachable", async () => {
    const cases: Record<string, () => Response>[] = [
      { "/api/me": json({}, 404) },
      { "/api/me": () => new Response("<!doctype html>", { status: 200 }) },
      { "/api/me": json({ hello: "world" }) },
      {},
    ];
    for (const responses of cases) {
      const { fn } = fakeFetch(responses);
      expect((await runDetection(fn, true, [])).kind).toBe("unreachable");
    }
  });

  test("served by the front: a failure is retried, then unreachable, never the workbench", async () => {
    const { fn, calls } = fakeFetch({ "/api/me": json({}, 502) });
    const d = await runDetection(fn, true, [1, 1]);
    expect(d.kind).toBe("unreachable");
    expect(calls.filter((c) => c.url === "/api/me").length).toBe(3);
    const offline = fakeFetch({});
    expect((await runDetection(offline.fn, true, [1])).kind).toBe(
      "unreachable",
    );
  });

  test("served by the front: a retry that answers signs in", async () => {
    let n = 0;
    const fn = async (url: string) => {
      if (url !== "/api/me") return new Response("", { status: 404 });
      n += 1;
      if (n === 1) throw new TypeError("network");
      return new Response(JSON.stringify(ME), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };
    const d = await runDetection(fn, true, [1]);
    expect(d.kind).toBe("front");
  });
});

describe("ensureTimezone", () => {
  test("a known timezone posts nothing", async () => {
    const { fn, calls } = fakeFetch({});
    await ensureTimezone(parseMe(ME) as FrontMe, fn);
    expect(calls).toHaveLength(0);
  });

  test("no timezone yet: the phone's is posted, once per page", async () => {
    const { fn, calls } = fakeFetch({
      "/api/me/timezone": () => new Response(null, { status: 204 }),
    });
    const me = parseMe({ ...ME, timezone: null }) as FrontMe;
    await ensureTimezone(me, fn);
    expect(calls.map((c) => c.url)).toEqual(["/api/me/timezone"]);
    expect(calls[0].init?.method).toBe("POST");
    const body = JSON.parse(String(calls[0].init?.body)) as {
      timezone: unknown;
    };
    expect(typeof body.timezone).toBe("string");
    expect(me.timezone).toBe(body.timezone);
    // A second mount (StrictMode, persona switch) does not post again.
    await ensureTimezone(parseMe({ ...ME, timezone: null }) as FrontMe, fn);
    expect(calls).toHaveLength(1);
  });

  test("a failed post never throws, so the socket still opens", async () => {
    const { fn } = fakeFetch({});
    expect(await postTimezone("Europe/Madrid", fn)).toBe(false);
    const refused = fakeFetch({
      "/api/me/timezone": json({ error: "bad" }, 400),
    });
    expect(await postTimezone("Europe/Madrid", refused.fn)).toBe(false);
  });
});

describe("postName", () => {
  test("posts the name and returns the one the front kept", async () => {
    const { fn, calls } = fakeFetch({
      "/api/me/name": json({ name: "Owen", restarting: true }),
    });
    expect(await postName("Owen", fn)).toBe("Owen");
    expect(calls[0].init?.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ name: "Owen" });
  });

  test("a refused or failed post is null and never throws", async () => {
    const refused = fakeFetch({
      "/api/me/name": json({ error: "bad_name" }, 400),
    });
    expect(await postName("", refused.fn)).toBeNull();
    const offline = fakeFetch({});
    expect(await postName("Owen", offline.fn)).toBeNull();
    const odd = fakeFetch({ "/api/me/name": json({ ok: true }) });
    expect(await postName("Owen", odd.fn)).toBeNull();
  });
});

describe("postPersona", () => {
  test("posts the persona and returns the one the front kept", async () => {
    const { fn, calls } = fakeFetch({
      "/api/me/persona": json({ persona: "buddy", changed: true }),
    });
    expect(await postPersona("buddy", fn)).toBe("buddy");
    expect(calls[0].init?.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({
      persona: "buddy",
    });
  });

  test("a refused or failed post is null and never throws", async () => {
    const refused = fakeFetch({
      "/api/me/persona": json({ error: "bad_persona" }, 400),
    });
    expect(await postPersona("abuelos", refused.fn)).toBeNull();
    expect(await postPersona("buddy", fakeFetch({}).fn)).toBeNull();
  });
});

describe("parseMe", () => {
  test("fills defaults the front may leave out", () => {
    const me = parseMe({
      person: { id: "x", name: "Bo" },
      personas: [{ name: "buddy" }, { label: "no name" }],
    }) as FrontMe;
    expect(me.privacy_url).toBe("/privacy");
    expect(me.personas).toEqual([{ name: "buddy", label: "buddy", blurb: "" }]);
    expect(me.persona).toBe("buddy");
    expect(me.timezone).toBeNull();
  });

  test("their persona; an older front's default_persona stands in", () => {
    expect((parseMe(ME) as FrontMe).persona).toBe("chief");
    const older = { ...ME, persona: undefined, default_persona: "buddy" };
    expect((parseMe(older) as FrontMe).persona).toBe("buddy");
  });
});

describe("allowanceWarning", () => {
  const a = (today: number, total: number) => ({
    today_usd: today,
    daily_usd: 1,
    total_usd: total,
    total_limit_usd: 5,
  });
  test("quiet under 80%", () => {
    expect(allowanceWarning(a(0.79, 3.9))).toBeNull();
    expect(allowanceWarning(null)).toBeNull();
  });
  test("names the allowance used the most", () => {
    expect(allowanceWarning(a(0.8, 1))).toBe("today");
    expect(allowanceWarning(a(0.85, 4.5))).toBe("total");
  });
  test("a zero limit never warns", () => {
    expect(
      allowanceWarning({
        today_usd: 1,
        daily_usd: 0,
        total_usd: 1,
        total_limit_usd: 0,
      }),
    ).toBeNull();
  });
});

describe("frontPhase", () => {
  const base = {
    frontStatus: null,
    frontHalt: null,
    connected: true,
    sessionReady: true,
    sessionError: null,
  };
  test("normal once hello says ready", () => {
    expect(frontPhase(base)).toBeNull();
  });
  test("waking, then connecting until hello", () => {
    expect(
      frontPhase({
        ...base,
        sessionReady: false,
        frontStatus: { state: "waking", message: null },
      })?.kind,
    ).toBe("waking");
    expect(frontPhase({ ...base, sessionReady: false })?.kind).toBe(
      "connecting",
    );
  });
  test("4401 is the invite screen; 4402 out of time, with the front's words", () => {
    expect(
      frontPhase({
        ...base,
        connected: false,
        frontHalt: { code: FRONT_CLOSE.NO_ACCESS, retryAt: null },
      }),
    ).toEqual({ kind: "invite", message: null });
    expect(
      frontPhase({
        ...base,
        connected: false,
        frontStatus: { state: "over_quota", message: "See you tomorrow." },
        frontHalt: { code: FRONT_CLOSE.OVER_QUOTA, retryAt: null },
      }),
    ).toEqual({ kind: "over_quota", message: "See you tomorrow." });
  });
  test("4403 / 4500 retry with a time", () => {
    const p = frontPhase({
      ...base,
      connected: false,
      frontHalt: { code: FRONT_CLOSE.BUSY, retryAt: 123 },
    });
    expect(p).toEqual({
      kind: "refused",
      state: "busy",
      message: null,
      retryAt: 123,
    });
    expect(
      frontPhase({
        ...base,
        connected: false,
        frontHalt: { code: FRONT_CLOSE.ERROR, retryAt: 5 },
      })?.kind,
    ).toBe("refused");
  });
  test("a plain disconnect is the orb's own reconnecting", () => {
    expect(frontPhase({ ...base, connected: false })).toBeNull();
  });
});

describe("cardsFor", () => {
  test("every persona ends with the switch card", () => {
    expect(cardsFor("chief")).toHaveLength(5);
    expect(cardsFor("librarian")).toHaveLength(4);
    expect(cardsFor("buddy")).toHaveLength(4);
    expect(cardsFor("someone-else")).toHaveLength(1);
  });
});
