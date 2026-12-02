/**
 * The three shared states (§16.11 C-482/C-483).
 *
 * These are the only places an empty list, a failed request, or a pending
 * load may speak, so their semantics are accessibility contract, not styling:
 * `role="status"` is polite, `role="alert"` is assertive, and a retry button
 * must exist only when there is something to retry.
 */
import assert from "node:assert/strict";
// See the note in tests/web/run.sh: `tsx` needs this binding at runtime.
import React from "react";
import { afterEach, describe, test } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { EmptyState, ErrorState, Spinner } from "../../../apps/web/src/components/States";
import { COPY } from "../../../apps/web/src/lib/persian";

afterEach(() => cleanup());

describe("Spinner", () => {
  test("announces itself politely with the default label", () => {
    render(<Spinner />);
    const status = screen.getByRole("status");
    assert.equal(status.getAttribute("aria-live"), "polite");
    assert.ok(status.textContent?.includes("در حال بارگذاری"));
  });

  test("accepts a caller's label", () => {
    render(<Spinner label="در حال ذخیره" />);
    assert.ok(screen.getByRole("status").textContent?.includes("در حال ذخیره"));
  });
});

describe("EmptyState", () => {
  test("renders the approved sentence in a polite status region", () => {
    render(<EmptyState message={COPY.emptyComments} />);
    const status = screen.getByRole("status");
    assert.equal(status.textContent, COPY.emptyComments);
  });
});

describe("ErrorState", () => {
  test("is an alert, not a status", () => {
    render(<ErrorState message={COPY.commentsLoadFailed} />);
    assert.equal(screen.getByRole("alert").textContent?.includes(COPY.commentsLoadFailed), true);
  });

  test("shows the approved retry button only when a handler is given", () => {
    const { unmount } = render(<ErrorState message="x" />);
    assert.equal(screen.queryByRole("button"), null);
    unmount();

    render(<ErrorState message="x" onRetry={() => {}} />);
    assert.ok(screen.getByRole("button", { name: COPY.retry }));
  });

  test("the retry button calls the handler exactly once per click", () => {
    let calls = 0;
    render(<ErrorState message="x" onRetry={() => { calls += 1; }} />);
    fireEvent.click(screen.getByRole("button", { name: COPY.retry }));
    assert.equal(calls, 1);
  });
});
