/** Recommendation hydration must not create a new load callback/effect loop. */
import assert from "node:assert/strict";
import React from "react";
import { afterEach, describe, test } from "node:test";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

import { RecommendationsPage } from "../../../apps/web/src/features/recommendations/RecommendationsPage";

const TITLE_ID = "00000000-0000-5000-8000-000000000042";
const batch = {
  results: [{ title_id: TITLE_ID, position: 0, reason_codes: [], score_bucket: "high" }],
  next_cursor: null,
  snapshot_id: "20261218T000000Z",
  has_more: false,
  exposure_id: "00000000-0000-4000-8000-000000000001",
  model_version: "test",
};
const card = {
  id: TITLE_ID,
  title_fa: "نمونه",
  title_original: "Sample",
  title_en: "Sample",
  content_type: "film",
  animation_subtype: null,
  release_year: 2024,
  age_band: "12+",
  age_rating_is_fallback: false,
  genres: [],
  poster_url: null,
};

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => cleanup());

describe("recommendation hydration", () => {
  test("fetching cards does not retrigger the recommendation request", async () => {
    const originalFetch = globalThis.fetch;
    const originalObserver = globalThis.IntersectionObserver;
    const calls: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      calls.push(url);
      if (url === "/api/recommendations/") return json(batch);
      if (url === `/api/titles/${TITLE_ID}/`) return json(card);
      if (url === "/api/interactions/events/") return new Response(null, { status: 204 });
      throw new Error(`unexpected request: ${url}`);
    }) as typeof fetch;
    globalThis.IntersectionObserver = class {
      observe() {}
      disconnect() {}
    } as typeof IntersectionObserver;

    try {
      render(<RecommendationsPage />);
      await screen.findByText("نمونه");
      await waitFor(() => {
        assert.equal(calls.filter((url) => url === "/api/recommendations/").length, 1);
      });
      // Let any effect caused by the card state update run before checking.
      await new Promise((resolve) => setTimeout(resolve, 50));
      assert.equal(calls.filter((url) => url === "/api/recommendations/").length, 1);
      assert.equal(calls.filter((url) => url === `/api/titles/${TITLE_ID}/`).length, 1);
      assert.equal(calls.filter((url) => url === "/api/interactions/events/").length, 1);
    } finally {
      globalThis.fetch = originalFetch;
      if (originalObserver === undefined) {
        Reflect.deleteProperty(globalThis, "IntersectionObserver");
      } else {
        globalThis.IntersectionObserver = originalObserver;
      }
    }
  });
});
