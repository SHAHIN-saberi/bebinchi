/**
 * `lib/api.ts` — error shapes and the single CSRF retry (C-136/C-139).
 *
 * The backend answers failures in exactly two shapes, `{detail}` and
 * `{field: [msg]}`, and the SPA has to expose both without string parsing. The
 * 403 retry exists because the token rotates between tabs; it must happen
 * exactly once and only when a token is actually present.
 */
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import { api, ApiFailure, uploadPhoto } from "../../../apps/web/src/lib/api";
import { type DomHarness, installDom, jsonResponse, stubFetch } from "./helpers";

let dom: DomHarness;

beforeEach(() => {
  dom = installDom();
});

afterEach(() => {
  dom.dispose();
});

describe("ApiFailure", () => {
  test("a `detail` payload becomes the message", async () => {
    const fetchLog = stubFetch(
      jsonResponse(429, { detail: "درخواست شما موقتاً محدود شده است." }),
    );
    try {
      await assert.rejects(api.get("/api/x/"), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.status, 429);
        assert.equal(error.detail, "درخواست شما موقتاً محدود شده است.");
        assert.deepEqual(error.fields, {});
        assert.equal(error.message, "درخواست شما موقتاً محدود شده است.");
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });

  test("a field map is exposed per field with a first-message helper", async () => {
    const fetchLog = stubFetch(
      jsonResponse(400, {
        email: ["این ایمیل قبلاً ثبت شده است."],
        password: ["رمز عبور کوتاه است.", "رمز عبور ضعیف است."],
      }),
    );
    try {
      await assert.rejects(api.post("/api/auth/register/", {}), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.detail, null);
        assert.equal(error.fieldMessage("email"), "این ایمیل قبلاً ثبت شده است.");
        assert.equal(error.fieldMessage("password"), "رمز عبور کوتاه است.");
        assert.equal(error.fieldMessage("display_name"), null);
        // Without a `detail`, the message falls back to the status so a log
        // line is never empty.
        assert.equal(error.message, "HTTP 400");
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });

  test("the nested `errors` bag is left alone, not flattened into a field", async () => {
    const fetchLog = stubFetch(
      jsonResponse(400, { errors: { events: { 0: { kind: ["نامعتبر"] } } } }),
    );
    try {
      await assert.rejects(api.post("/api/events/", {}), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.deepEqual(error.fields, {});
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });

  test("a bare string value is wrapped in a one-element list", async () => {
    const fetchLog = stubFetch(jsonResponse(400, { body: "متن نظر خالی است." }));
    try {
      await assert.rejects(api.post("/api/x/", {}), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.fieldMessage("body"), "متن نظر خالی است.");
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });

  test("a malformed or empty body still yields a typed failure", async () => {
    const fetchLog = stubFetch(new Response("<html>502</html>", { status: 502 }));
    try {
      await assert.rejects(api.get("/api/x/"), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.status, 502);
        assert.equal(error.detail, null);
        assert.equal(error.message, "HTTP 502");
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });
});

describe("request shaping", () => {
  test("GET sends no body and no CSRF header", async () => {
    dom.cookie("csrftoken=abc; path=/");
    const fetchLog = stubFetch(jsonResponse(200, { ok: true }));
    try {
      await api.get("/api/catalog/");
      const call = fetchLog.calls[0];
      assert.ok(call);
      assert.equal(call.url, "/api/catalog/");
      assert.equal(call.init.method, "GET");
      assert.equal(call.init.body, undefined);
      assert.equal(call.init.credentials, "same-origin");
      const headers = call.init.headers as Record<string, string>;
      assert.equal(headers["X-CSRFToken"], undefined);
      assert.equal(headers["Content-Type"], undefined);
    } finally {
      fetchLog.restore();
    }
  });

  test("POST sends JSON and the CSRF header", async () => {
    dom.cookie("csrftoken=tok-1; path=/");
    const fetchLog = stubFetch(jsonResponse(201, { id: 1 }));
    try {
      const created = await api.post<{ id: number }>("/api/x/", { a: 1 });
      assert.deepEqual(created, { id: 1 });
      const call = fetchLog.calls[0];
      assert.ok(call);
      assert.equal(call.init.method, "POST");
      assert.equal(call.init.body, JSON.stringify({ a: 1 }));
      const headers = call.init.headers as Record<string, string>;
      assert.equal(headers["X-CSRFToken"], "tok-1");
      assert.equal(headers["Content-Type"], "application/json; charset=utf-8");
    } finally {
      fetchLog.restore();
    }
  });

  test("a 204 resolves to undefined instead of parsing an empty body", async () => {
    const fetchLog = stubFetch(new Response(null, { status: 204 }));
    try {
      assert.equal(await api.delete("/api/x/"), undefined);
    } finally {
      fetchLog.restore();
    }
  });
});

describe("the single CSRF retry", () => {
  test("403 on a write retries once with the refreshed cookie", async () => {
    dom.cookie("csrftoken=stale; path=/");
    const fetchLog = stubFetch(jsonResponse(403, { detail: "CSRF" }), jsonResponse(200, { ok: true }));
    try {
      // The rotation another tab would cause, applied while the first request
      // is in flight: the retry has to pick the *new* value up.
      fetchLog.onCall[0] = () => {
        dom.cookie("csrftoken=fresh; path=/");
      };
      const result = await api.post<{ ok: boolean }>("/api/x/", {});
      assert.deepEqual(result, { ok: true });
      assert.equal(fetchLog.calls.length, 2);
      const first = fetchLog.calls[0];
      const second = fetchLog.calls[1];
      assert.ok(first && second);
      assert.equal((first.init.headers as Record<string, string>)["X-CSRFToken"], "stale");
      assert.equal((second.init.headers as Record<string, string>)["X-CSRFToken"], "fresh");
    } finally {
      fetchLog.restore();
    }
  });

  test("a second 403 surfaces the failure instead of looping", async () => {
    dom.cookie("csrftoken=stale; path=/");
    const fetchLog = stubFetch(jsonResponse(403, { detail: "CSRF" }), jsonResponse(403, { detail: "CSRF" }));
    try {
      await assert.rejects(api.post("/api/x/", {}), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.status, 403);
        return true;
      });
      assert.equal(fetchLog.calls.length, 2);
    } finally {
      fetchLog.restore();
    }
  });

  test("no cookie, no retry: the 403 is a real permission failure", async () => {
    dom.clearCookies();
    const fetchLog = stubFetch(jsonResponse(403, { detail: "forbidden" }));
    try {
      await assert.rejects(api.post("/api/x/", {}), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.status, 403);
        return true;
      });
      assert.equal(fetchLog.calls.length, 1);
    } finally {
      fetchLog.restore();
    }
  });

  test("a 403 on GET is never retried", async () => {
    dom.cookie("csrftoken=live; path=/");
    const fetchLog = stubFetch(jsonResponse(403, { detail: "no session" }));
    try {
      await assert.rejects(api.get("/api/auth/me/"));
      assert.equal(fetchLog.calls.length, 1);
    } finally {
      fetchLog.restore();
    }
  });
});

describe("uploadPhoto", () => {
  test("posts multipart with the CSRF header and no JSON content type", async () => {
    dom.cookie("csrftoken=tok-2; path=/");
    const fetchLog = stubFetch(new Response(null, { status: 204 }));
    try {
      const file = new File(["x"], "me.png", { type: "image/png" });
      await uploadPhoto(file);
      const call = fetchLog.calls[0];
      assert.ok(call);
      assert.equal(call.url, "/api/auth/me/photo/");
      assert.equal(call.init.method, "POST");
      assert.ok(call.init.body instanceof FormData);
      const headers = call.init.headers as Record<string, string>;
      assert.equal(headers["X-CSRFToken"], "tok-2");
      assert.equal(headers["Content-Type"], undefined);
    } finally {
      fetchLog.restore();
    }
  });

  test("a rejected upload throws the parsed failure", async () => {
    const fetchLog = stubFetch(jsonResponse(400, { image: ["فایل تصویری نیست."] }));
    try {
      const file = new File(["x"], "me.txt", { type: "text/plain" });
      await assert.rejects(uploadPhoto(file), (error: unknown) => {
        assert.ok(error instanceof ApiFailure);
        assert.equal(error.fieldMessage("image"), "فایل تصویری نیست.");
        return true;
      });
    } finally {
      fetchLog.restore();
    }
  });
});
