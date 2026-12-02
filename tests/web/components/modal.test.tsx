/**
 * `Modal` (§16.11 C-483).
 *
 * Four behaviours are asserted, because four are what make the dialog usable
 * without a mouse: it is a labelled modal dialog, focus moves inside it, Esc
 * closes exactly once, and closing returns focus to whatever opened it.
 */
import assert from "node:assert/strict";
// See the note in tests/web/run.sh: `tsx` needs this binding at runtime.
import React from "react";
import { afterEach, describe, test } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { Modal } from "../../../apps/web/src/components/Modal";
import { COPY } from "../../../apps/web/src/lib/persian";

afterEach(() => cleanup());

function renderModal(open = true, onClose: () => void = () => {}) {
  return render(
    <Modal open={open} title="بادبادک" onClose={onClose}>
      <p>جزئیات</p>
    </Modal>,
  );
}

describe("Modal", () => {
  test("is a labelled modal dialog", () => {
    renderModal();
    const dialog = screen.getByRole("dialog");
    assert.equal(dialog.getAttribute("aria-modal"), "true");
    const labelledBy = dialog.getAttribute("aria-labelledby");
    assert.ok(labelledBy);
    assert.equal(document.getElementById(labelledBy)?.textContent, "بادبادک");
  });

  test("renders nothing while closed", () => {
    renderModal(false);
    assert.equal(screen.queryByRole("dialog"), null);
  });

  test("the close control is labelled, not a bare glyph", () => {
    renderModal();
    const close = screen.getByRole("button", { name: COPY.closePreview });
    assert.ok(close);
  });

  test("Escape closes the dialog", () => {
    let closes = 0;
    renderModal(true, () => {
      closes += 1;
    });
    fireEvent.keyDown(document, { key: "Escape" });
    assert.equal(closes, 1);
  });

  test("a non-Escape key does not close it", () => {
    let closes = 0;
    renderModal(true, () => {
      closes += 1;
    });
    fireEvent.keyDown(document, { key: "Enter" });
    assert.equal(closes, 0);
  });

  test("clicking the backdrop closes it, clicking the panel does not", () => {
    let closes = 0;
    renderModal(true, () => {
      closes += 1;
    });
    const dialog = screen.getByRole("dialog");
    fireEvent.mouseDown(dialog);
    assert.equal(closes, 0);
    const backdrop = dialog.parentElement;
    assert.ok(backdrop);
    fireEvent.mouseDown(backdrop);
    assert.equal(closes, 1);
  });

  test("focus starts inside the dialog", () => {
    renderModal();
    const dialog = screen.getByRole("dialog");
    assert.ok(dialog.contains(document.activeElement));
  });

  test("closing returns focus to the opener", () => {
    const opener = document.createElement("button");
    opener.textContent = "باز کن";
    document.body.appendChild(opener);
    opener.focus();
    assert.equal(document.activeElement, opener);

    const { unmount } = renderModal(true);
    // Focus moved into the dialog on mount.
    assert.notEqual(document.activeElement, opener);
    unmount();
    assert.equal(document.activeElement, opener);
    opener.remove();
  });
});
