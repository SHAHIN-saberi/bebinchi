import { useState } from "react";

import { useAuth } from "./AuthProvider";
import { COPY } from "../../lib/persian";
import { ApiFailure, api } from "../../lib/api";

export function LoginPage(): React.ReactElement {
  const { signIn } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    const failure = await signIn(email, password);
    setBusy(false);
    if (failure !== null) {
      // One generic sentence for both wrong password and unknown address
      // (C-430) — the form must not become an account-existence oracle.
      setMessage(failure.status === 400 ? COPY.loginFailed : failure.message);
    }
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="mb-6 text-2xl font-bold">ورود</h1>
      <form onSubmit={onSubmit} className="grid gap-4" noValidate>
        <label className="grid gap-1">
          <span>ایمیل</span>
          <input
            type="email"
            name="email"
            autoComplete="username"
            inputMode="email"
            dir="ltr"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            aria-invalid={message !== null}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
        </label>
        <label className="grid gap-1">
          <span>رمز عبور</span>
          <input
            type="password"
            name="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={message !== null}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
        </label>

        {message === null ? null : (
          <p role="alert" className="text-[var(--color-danger)]">
            {message}
          </p>
        )}

        <button
          type="submit"
          disabled={busy}
          className="min-h-11 rounded-lg bg-[var(--color-ink)] px-4 py-2 text-white disabled:opacity-60"
        >
          {busy ? "در حال ورود…" : "ورود"}
        </button>
      </form>
      <p className="mt-6 text-center text-sm text-[var(--color-ink-muted)]">
        حساب کاربری نداری؟{" "}
        <a href="/register" className="font-bold text-[var(--color-ink)] underline underline-offset-4">
          ثبت‌نام کن
        </a>
      </p>
    </div>
  );
}

export function RegisterPage(): React.ReactElement {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [optIn, setOptIn] = useState(true);
  const [failure, setFailure] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      await api.post<unknown>("/api/auth/register/", {
        email,
        password,
        personalization_opt_in: optIn,
      });
      window.location.assign("/recommendations");
    } catch (error) {
      setFailure(error instanceof ApiFailure ? error : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="mb-6 text-2xl font-bold">ساخت حساب</h1>
      <form onSubmit={onSubmit} className="grid gap-4" noValidate>
        <label className="grid gap-1">
          <span>ایمیل</span>
          <input
            type="email"
            name="email"
            autoComplete="email"
            dir="ltr"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            aria-describedby={failure?.fieldMessage("email") !== null ? "email-error" : undefined}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
        </label>
        {failure?.fieldMessage("email") === null || failure === null ? null : (
          <p id="email-error" role="alert" className="text-[var(--color-danger)]">
            {failure.fieldMessage("email")}
          </p>
        )}

        <label className="grid gap-1">
          <span>رمز عبور</span>
          <input
            type="password"
            name="password"
            autoComplete="new-password"
            minLength={10}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
          <span className="text-sm text-[var(--color-ink-muted)]">دست‌کم ۱۰ نویسه</span>
        </label>
        {failure?.fieldMessage("password") === null || failure === null ? null : (
          <p role="alert" className="text-[var(--color-danger)]">
            {failure.fieldMessage("password")}
          </p>
        )}

        <fieldset className="grid gap-2 rounded-lg border border-[var(--color-border)] p-3">
          <legend className="px-1">شخصی‌سازی پیشنهادها</legend>
          <p className="text-sm text-[var(--color-ink-muted)]">
            برای پیشنهاد شخصی، اجازه بده سلیقه‌ات را از روی امتیازها و رفتار تو یاد بگیریم.
            اگر نخواهی، فقط فهرست فیلم‌ها را می‌بینی.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              aria-pressed={optIn}
              onClick={() => setOptIn(true)}
              className={`min-h-11 rounded-lg border px-4 ${optIn ? "border-[var(--color-ink)] bg-[var(--color-surface-alt)]" : "border-[var(--color-border)]"}`}
            >
              موافقم
            </button>
            <button
              type="button"
              aria-pressed={!optIn}
              onClick={() => setOptIn(false)}
              className={`min-h-11 rounded-lg border px-4 ${!optIn ? "border-[var(--color-ink)] bg-[var(--color-surface-alt)]" : "border-[var(--color-border)]"}`}
            >
              نمی‌خواهم
            </button>
          </div>
        </fieldset>

        {failure !== null && failure.detail !== null ? (
          <p role="alert" className="text-[var(--color-danger)]">
            {failure.detail}
          </p>
        ) : null}

        <button
          type="submit"
          disabled={busy}
          className="min-h-11 rounded-lg bg-[var(--color-ink)] px-4 py-2 text-white disabled:opacity-60"
        >
          {busy ? "در حال ساخت…" : "ساخت حساب"}
        </button>
      </form>
      <p className="mt-6 text-center text-sm text-[var(--color-ink-muted)]">
        قبلاً حساب ساخته‌ای؟{" "}
        <a href="/login" className="font-bold text-[var(--color-ink)] underline underline-offset-4">
          وارد شو
        </a>
      </p>
    </div>
  );
}

