/** Registration must be discoverable from the login screen, and vice versa. */
import assert from "node:assert/strict";
import React from "react";
import { afterEach, describe, test } from "node:test";
import { cleanup, render, screen } from "@testing-library/react";

import { AuthProvider } from "../../../apps/web/src/features/auth/AuthProvider";
import { LoginPage, RegisterPage } from "../../../apps/web/src/features/auth/LoginPage";

afterEach(() => cleanup());

function renderAuthPage(page: React.ReactElement) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response("{}", { status: 403 });
  const result = render(<AuthProvider>{page}</AuthProvider>);
  return {
    ...result,
    restoreFetch: () => { globalThis.fetch = originalFetch; },
  };
}

describe("authentication page navigation", () => {
  test("login clearly links to account registration", () => {
    const rendered = renderAuthPage(<LoginPage />);
    try {
      const link = screen.getByRole("link", { name: "ثبت‌نام کن" });
      assert.equal(link.getAttribute("href"), "/register");
    } finally {
      rendered.restoreFetch();
    }
  });

  test("registration links back to login", () => {
    const rendered = renderAuthPage(<RegisterPage />);
    try {
      const link = screen.getByRole("link", { name: "وارد شو" });
      assert.equal(link.getAttribute("href"), "/login");
    } finally {
      rendered.restoreFetch();
    }
  });
});
