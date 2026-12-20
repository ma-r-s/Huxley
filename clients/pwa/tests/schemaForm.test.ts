// What a skill page's Save sends (src/lib/schemaForm.ts savePayload).
// Run: bun test (from clients/pwa).

import { expect, test } from "bun:test";
import { type FieldDescriptor, savePayload } from "../src/lib/schemaForm";

const fields = [
  { name: "watchlist", kind: "array_of_strings" },
  { name: "currency", kind: "enum" },
  { name: "label", kind: "string" },
  { name: "api_key", kind: "secret" },
] as FieldDescriptor[];

test("a field that was empty is left out, so a front keeps what it holds", () => {
  // A skill that's off shows empty fields; its watchlist waits in the
  // front. Changing only the currency must not send watchlist: [].
  const out = savePayload(
    fields,
    { watchlist: "", currency: "EUR", label: "" },
    {},
  );
  expect(out).toEqual({ currency: "EUR" });
});

test("a field emptied by the person goes as null", () => {
  const out = savePayload(
    fields,
    { watchlist: "", currency: "USD", label: "" },
    { watchlist: ["AAPL"], currency: "USD", label: "mine" },
  );
  expect(out).toEqual({ watchlist: null, currency: "USD", label: null });
});

test("filled fields go as values, keys never", () => {
  const out = savePayload(
    fields,
    { watchlist: "NVDA, TSLA", currency: "USD", label: "x", api_key: "k" },
    {},
  );
  expect(out).toEqual({
    watchlist: ["NVDA", "TSLA"],
    currency: "USD",
    label: "x",
  });
});
