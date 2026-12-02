/**
 * JSDOM bootstrap for component tests (C-453).
 *
 * Loaded with `--import`, so it runs before any test module and before the
 * application modules that touch `document` at import time. It installs the
 * globals React DOM needs; it does not stub `fetch`, `matchMedia` or anything
 * else a test might want to control itself.
 *
 *   node --import=tsx --import=./tests/web/setup-dom.mjs \
 *        --test tests/web/components/
 *
 * `node:test` is still the runner; this file only prepares the environment.
 */
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html lang=\"fa\" dir=\"rtl\"><body></body></html>", {
  url: "http://localhost:8000/",
  pretendToBeVisual: true,
});

const globals = {
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLAnchorElement: dom.window.HTMLAnchorElement,
  HTMLButtonElement: dom.window.HTMLButtonElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLTextAreaElement: dom.window.HTMLTextAreaElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeList: dom.window.NodeList,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  KeyboardEvent: dom.window.KeyboardEvent,
  MouseEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
  cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window),
  IS_REACT_ACT_ENVIRONMENT: true,
};

for (const [key, value] of Object.entries(globals)) {
  if (!(key in globalThis)) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  }
}

// `matchMedia` is not implemented by JSDOM and the app asks for
// `prefers-reduced-motion` (C-483); a fixed "no preference" answer keeps the
// component tree deterministic.
if (typeof dom.window.matchMedia !== "function") {
  dom.window.matchMedia = (query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false;
    },
  });
  Object.defineProperty(globalThis, "matchMedia", {
    value: dom.window.matchMedia,
    configurable: true,
    writable: true,
  });
}

// `window.scrollTo` is called by the router on navigate; JSDOM throws
// "not implemented" for it, which would fail an otherwise correct navigation.
dom.window.scrollTo = () => {};
