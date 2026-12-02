/**
 * `readCsrfToken` / `csrfHeaders` (C-139, C-458).
 *
 * The token lives in a readable cookie because the SPA has to echo it; these
 * tests fix the parsing rules so a future "improvement" cannot quietly break
 * the header bag on a real cookie string.
 */
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import { csrfHeaders, readCsrfToken } from "../../../apps/web/src/lib/csrf";
import { type DomHarness, installDom } from "./helpers";

let dom: DomHarness;

beforeEach(() => {
  dom = installDom();
});

afterEach(() => {
  dom.dispose();
});

describe("readCsrfToken", () => {
  test("returns null when the cookie string is empty", () => {
    dom.clearCookies();
    assert.equal(readCsrfToken(""), null);
  });

  test("reads the token from a realistic cookie string", () => {
    const cookie = "sessionid=abc; csrftoken=Fq3z9Kp2Lm7Qv8Rt; other=1";
    assert.equal(readCsrfToken(cookie), "Fq3z9Kp2Lm7Qv8Rt");
  });

  test("a longer cookie name that shares a prefix is not mistaken for it", () => {
    // `csrftoken_extra` must not satisfy `startsWith("csrftoken=")`.
    assert.equal(readCsrfToken("csrftoken_extra=zzz"), null);
  });

  test("percent-encoded values are decoded", () => {
    assert.equal(readCsrfToken("csrftoken=a%2Bb%3Dc"), "a+b=c");
  });

  test("falls back to document.cookie when no argument is given", () => {
    dom.clearCookies();
    dom.cookie("csrftoken=fromDocument; path=/");
    assert.equal(readCsrfToken(), "fromDocument");
  });

  test("an empty cookie value reads as null, not as an empty header", () => {
    assert.equal(readCsrfToken("csrftoken=; path=/"), null);
  });
});

describe("csrfHeaders", () => {
  test("no token, no header", () => {
    assert.deepEqual(csrfHeaders(null), {});
  });

  test("a token becomes exactly one header", () => {
    assert.deepEqual(csrfHeaders("abc"), { "X-CSRFToken": "abc" });
  });

  test("reads the live cookie by default", () => {
    dom.clearCookies();
    dom.cookie("csrftoken=live; path=/");
    assert.deepEqual(csrfHeaders(), { "X-CSRFToken": "live" });
  });
});
