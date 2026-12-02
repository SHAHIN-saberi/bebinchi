/**
 * `parseRoute` (§16.11).
 *
 * The router is hand-rolled, so the path table is the contract: a typo in a
 * path is a not-found page rather than a redirect, and trailing slashes are
 * not silently normalised.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { parseRoute } from "../../../apps/web/src/app/router";

describe("parseRoute", () => {
  test("every approved path maps to its route", () => {
    const table: Array<[string, string]> = [
      ["/", "landing"],
      ["/login", "login"],
      ["/register", "register"],
      ["/home", "home"],
      ["/catalog", "catalog"],
      ["/recommendations", "recommendations"],
      ["/profile", "profile"],
      ["/management", "management"],
    ];
    for (const [path, name] of table) {
      assert.equal(parseRoute(path).name, name, path);
    }
  });

  test("an unknown path is a not-found route, not a redirect", () => {
    assert.equal(parseRoute("/nope").name, "notFound");
    assert.equal(parseRoute("/catalog/12").name, "notFound");
    assert.equal(parseRoute("").name, "notFound");
  });

  test("case and trailing slashes are significant", () => {
    // Django serves the SPA shell for the catch-all; the client router decides,
    // and it should not invent aliases the specification never approved.
    assert.equal(parseRoute("/Catalog").name, "notFound");
    assert.equal(parseRoute("/catalog/").name, "notFound");
    assert.equal(parseRoute("/login/").name, "notFound");
  });

  test("query strings and hashes are not part of the path", () => {
    // `window.location.pathname` never contains them; asserting the parser
    // sees exactly that keeps a caller from passing `location.href` by mistake.
    assert.equal(parseRoute("/catalog").name, "catalog");
    assert.equal(parseRoute("/catalog?genre=drama").name, "notFound");
  });
});
