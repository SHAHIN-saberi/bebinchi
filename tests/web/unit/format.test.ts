/**
 * Presentation helpers in `lib/format.ts`.
 *
 * `monogram` is the only poster substitute V1 ships, so its edge cases are
 * user-visible; the other two helpers are small but shared across features.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { classNames, monogram, pluralComment } from "../../../apps/web/src/lib/format";

describe("monogram", () => {
  test("takes the first character of a Persian title", () => {
    assert.equal(monogram("بادبادک"), "ب");
  });

  test("trims leading whitespace before choosing", () => {
    assert.equal(monogram("   دزدان دریایی"), "د");
  });

  test("an empty or whitespace-only title renders the approved placeholder", () => {
    assert.equal(monogram(""), "؟");
    assert.equal(monogram("   "), "؟");
  });

  test("a Latin title is uppercased", () => {
    assert.equal(monogram("dune"), "D");
  });

  test("a digit is kept as-is", () => {
    assert.equal(monogram("1917"), "1");
  });

  test("an astral-plane first character is not split in half", () => {
    // `Array.from` iterates by code point; `title[0]` would return a lone
    // surrogate half and render a replacement glyph.
    const first = monogram("𝔻une");
    assert.equal(Array.from(first).length, 1);
    assert.equal(first, "𝔻");
  });

  test("a combining mark stays attached to its base letter", () => {
    const title = "e\u0301clair"; // e + U+0301
    assert.equal(monogram(title), "E\u0301");
  });
});

describe("classNames", () => {
  test("joins the truthy parts with single spaces", () => {
    assert.equal(classNames("a", false, null, undefined, "b"), "a b");
  });

  test("an empty list becomes an empty string, not a stray space", () => {
    assert.equal(classNames(), "");
    assert.equal(classNames(false, null, undefined), "");
  });
});

describe("pluralComment", () => {
  test("zero has its own phrase", () => {
    assert.equal(pluralComment(0), "بدون نظر");
  });

  test("one is singular", () => {
    assert.equal(pluralComment(1), "یک نظر");
  });

  test("anything larger is plural", () => {
    assert.equal(pluralComment(2), "2 نظر");
    assert.equal(pluralComment(137), "137 نظر");
  });
});
