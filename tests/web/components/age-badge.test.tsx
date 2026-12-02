/**
 * `AgeBadge` (C-495, C-071–C-080).
 *
 * The fallback warning is the whole point of this component: a title whose
 * age is a project default must *say so* in words, not only in colour, and a
 * screen-reader user must hear the same caveat a sighted user reads.
 */
import assert from "node:assert/strict";
// `tsx` compiles TSX down to `React.createElement` with the app's compiler
// configuration, so the import is required at runtime even though the JSX
// transform used for type-checking does not reference it.
// eslint-disable-next-line @typescript-eslint/no-unused-vars
// See the note in tests/web/run.sh: `tsx` needs this binding at runtime.
import React from "react";
import { afterEach, describe, test } from "node:test";
import { cleanup, render, screen } from "@testing-library/react";

import { AgeBadge } from "../../../apps/web/src/components/Badge";
import { COPY } from "../../../apps/web/src/lib/persian";

afterEach(() => {
  // Each `render` mounts into the same document; without an explicit cleanup
  // the previous badge is still there and `getByRole("img")` finds two.
  cleanup();
});

describe("AgeBadge", () => {
  test("renders the band with Persian digits", () => {
    render(<AgeBadge band="12+" isFallback={false} />);
    const badge = screen.getByRole("img");
    assert.equal(badge.getAttribute("aria-label"), "۱۲+");
    assert.ok(badge.textContent?.includes("۱۲"));
  });

  test("a fallback badge carries the approved warning in its accessible name", () => {
    render(<AgeBadge band="12+" isFallback />);
    const badge = screen.getByRole("img");
    const label = badge.getAttribute("aria-label") ?? "";
    assert.ok(label.includes("۱۲"));
    assert.ok(label.includes(COPY.ageFallbackWarning));
    assert.equal(badge.getAttribute("title"), COPY.ageFallbackWarning);
  });

  test("a non-fallback badge has no warning title", () => {
    render(<AgeBadge band="18+" isFallback={false} />);
    assert.equal(screen.getByRole("img").getAttribute("title"), null);
  });

  test("each approved band renders", () => {
    for (const band of ["0+", "6+", "12+", "16+", "18+"]) {
      const { unmount } = render(<AgeBadge band={band} isFallback={false} />);
      assert.ok(screen.getByRole("img").getAttribute("aria-label"));
      unmount();
    }
  });
});
