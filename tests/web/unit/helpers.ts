/**
 * Shared harness for the web unit tests.
 *
 * These tests run on `node --test --import tsx`, which is the runner already
 * pinned in `apps/web/package.json`; no test framework is added. `jsdom` is a
 * dev dependency, so the DOM-dependent modules (cookie reading, fetch shims)
 * get a fresh environment per test instead of leaking state between files.
 */
import { JSDOM } from "jsdom";

export interface DomHarness {
  readonly window: JSDOM["window"];
  /** RFC 6265-ish cookie jar the module under test reads. */
  cookie(value: string): void;
  clearCookies(): void;
  dispose(): void;
}

/**
 * Installs a jsdom document on `globalThis` and returns a handle that can set
 * cookies the way a browser would.
 *
 * `document.cookie` is only writable through the jsdom window, so the harness
 * keeps the window around; the module under test sees `document` exactly as it
 * would in the browser.
 */
export function installDom(): DomHarness {
  const dom = new JSDOM("<!doctype html><html lang=\"fa\" dir=\"rtl\"><body></body></html>", {
    url: "http://localhost:8000/",
  });
  const globals = globalThis as unknown as Record<string, unknown>;
  globals.document = dom.window.document;
  globals.window = dom.window;

  return {
    window: dom.window,
    cookie(value: string) {
      dom.window.document.cookie = value;
    },
    clearCookies() {
      for (const entry of dom.window.document.cookie.split(";")) {
        const name = entry.split("=")[0]?.trim();
        if (name) dom.window.document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
      }
    },
    dispose() {
      delete globals.document;
      delete globals.window;
      dom.window.close();
    },
  };
}

/** A `Response` with JSON body, as `fetch` would hand it to `lib/api.ts`. */
export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

/** Records every request and returns queued responses in order. */
export interface FetchLog {
  calls: Array<{ url: string; init: RequestInit }>;
  /** Remaining responses; the last one is reused when the queue runs dry. */
  queue: Response[];
  /**
   * Side effects to run *before* the response at a given call index is handed
   * to the caller — e.g. rotating a CSRF cookie the way another tab would.
   * Keyed by the zero-based call index.
   */
  onCall: Array<(() => void) | undefined>;
  restore(): void;
}

export function stubFetch(...responses: Response[]): FetchLog {
  const original = globalThis.fetch;
  const log: FetchLog = {
    calls: [],
    queue: [...responses],
    onCall: [],
    restore() {
      globalThis.fetch = original;
    },
  };
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const index = log.calls.length;
    log.onCall[index]?.();
    log.calls.push({ url: String(input), init });
    const next = log.queue.length > 1 ? log.queue.shift() : log.queue[0];
    if (next === undefined) throw new Error(`stubFetch: no response queued for ${String(input)}`);
    return next.clone();
  }) as typeof fetch;
  return log;
}
