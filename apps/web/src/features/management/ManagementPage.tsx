import { useCallback, useEffect, useState } from "react";

import { useAuth } from "../auth/AuthProvider";
import { api, ApiFailure } from "../../lib/api";
import { COPY, persianDate } from "../../lib/persian";
import { ErrorState, Spinner } from "../../components/States";
import type { AccountRow } from "../../app/types";

type Tab = "comments" | "accounts" | "audit" | "archive";

interface QueueRow {
  id: string;
  title_id: string;
  body: string;
  contains_spoiler: boolean;
  status: string;
  created_at_utc: string;
  author_display_name: string;
}

interface AuditRow {
  id: number;
  actor_id: string | null;
  action: string;
  target_ref: string;
  created_at_utc: string;
}

/**
 * Management panel (§16.11), gated by the same role matrix the API enforces.
 *
 * The panel is **not** the security boundary: every tab makes a request that
 * the server checks. It only hides what the signed-in role cannot use, so a
 * moderator is not shown an archive button that would 403.
 */
export function ManagementPage(): React.ReactElement {
  const { profile } = useAuth();
  const [tab, setTab] = useState<Tab>("comments");

  if (profile === null) return <p className="py-8">{COPY.forbidden}</p>;
  if (profile.role === "user") return <p className="py-8">{COPY.forbidden}</p>;

  const tabs: Array<{ id: Tab; label: string; adminOnly?: boolean }> = [
    { id: "comments", label: "صف نظارت" },
    { id: "accounts", label: "حساب‌ها" },
    { id: "audit", label: "گزارش رویدادها" },
    { id: "archive", label: "بایگانی", adminOnly: true },
  ];

  return (
    <div className="grid gap-4 py-6">
      <h1 className="text-2xl font-bold">مدیریت</h1>

      <div role="tablist" aria-label="بخش‌های مدیریت" className="flex flex-wrap gap-2">
        {tabs
          .filter((item) => item.adminOnly !== true || profile.role === "admin")
          .map((item) => (
            <button
              key={item.id}
              role="tab"
              type="button"
              aria-selected={tab === item.id}
              aria-controls={`panel-${item.id}`}
              onClick={() => setTab(item.id)}
              className={`min-h-11 rounded-lg border px-4 ${
                tab === item.id
                  ? "border-[var(--color-ink)] bg-[var(--color-surface-alt)]"
                  : "border-[var(--color-border)]"
              }`}
            >
              {item.label}
            </button>
          ))}
      </div>

      <div id={`panel-${tab}`} role="tabpanel">
        {tab === "comments" ? <ModerationQueue /> : null}
        {tab === "accounts" ? <AccountList /> : null}
        {tab === "audit" ? <AuditList /> : null}
        {tab === "archive" ? <ArchivePanel /> : null}
      </div>
    </div>
  );
}

function ModerationQueue(): React.ReactElement {
  const [rows, setRows] = useState<QueueRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const body = await api.get<{ count: number; results: QueueRow[] }>("/api/management/comments/");
      setRows(body.results);
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure.detail ?? COPY.forbidden : COPY.forbidden);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(id: string, decision: "approve" | "reject") {
    await api.post(`/api/management/comments/${id}/decision/`, { decision });
    setRows((previous) => previous.filter((row) => row.id !== id));
  }

  if (loading) return <Spinner />;
  if (error !== null) return <ErrorState message={error} onRetry={() => void load()} />;
  if (rows.length === 0) return <p className="py-6 text-center">{COPY.emptyComments}</p>;

  return (
    <ul className="grid gap-3">
      {rows.map((row) => (
        <li key={row.id} className="grid gap-2 rounded-xl border border-[var(--color-border)] p-3">
          <div className="flex flex-wrap gap-2 text-sm text-[var(--color-ink-muted)]">
            <span>{row.author_display_name}</span>
            <span aria-hidden="true">·</span>
            <span>{persianDate(row.created_at_utc)}</span>
            {row.contains_spoiler ? <span>اسپویل</span> : null}
          </div>
          <p className="whitespace-pre-line">{row.body}</p>
          <div className="flex gap-2">
            <button type="button" onClick={() => void decide(row.id, "approve")} className="min-h-11 rounded-lg border border-[var(--color-border)] px-4">
              تأیید
            </button>
            <button type="button" onClick={() => void decide(row.id, "reject")} className="min-h-11 rounded-lg border border-[var(--color-danger)] px-4 text-[var(--color-danger)]">
              رد
            </button>
          </div>
        </li>
      ))}
    </ul>
  );
}

function AccountList(): React.ReactElement {
  const [rows, setRows] = useState<AccountRow[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const body = await api.get<{ count: number; results: AccountRow[] }>(
        `/api/management/accounts/?q=${encodeURIComponent(query)}`,
      );
      setRows(body.results);
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure.detail ?? COPY.forbidden : COPY.forbidden);
    }
  }, [query]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="grid gap-3">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void load();
        }}
        className="flex gap-2"
      >
        <label className="grid flex-1 gap-1">
          <span className="sr-only">جست‌وجوی حساب</span>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="ایمیل، نام نمایشی یا شناسه"
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
        </label>
        <button type="submit" className="min-h-11 rounded-lg border border-[var(--color-border)] px-4">
          جست‌وجو
        </button>
      </form>

      {error === null ? null : <ErrorState message={error} onRetry={() => void load()} />}

      <table className="w-full text-sm">
        <caption className="sr-only">فهرست حساب‌ها</caption>
        <thead>
          <tr className="text-start text-[var(--color-ink-muted)]">
            <th scope="col" className="p-2 text-start">شناسه</th>
            <th scope="col" className="p-2 text-start">نام نمایشی</th>
            <th scope="col" className="p-2 text-start">نقش</th>
            <th scope="col" className="p-2 text-start">عضویت</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-t border-[var(--color-border)]">
              <td className="p-2 font-mono text-xs" dir="ltr">{row.short_id}</td>
              <td className="p-2">{row.display_name ?? "—"}</td>
              <td className="p-2">{row.role}</td>
              <td className="p-2">{persianDate(row.date_joined)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AuditList(): React.ReactElement {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api
      .get<{ results: AuditRow[] }>("/api/management/audit/")
      .then((body) => setRows(body.results))
      .catch((failure: unknown) =>
        setError(failure instanceof ApiFailure ? failure.detail ?? COPY.forbidden : COPY.forbidden),
      );
  }, []);

  if (error !== null) return <ErrorState message={error} />;
  if (rows.length === 0) return <p className="py-6 text-center">رویدادی نیست.</p>;

  return (
    <ul className="grid gap-1 text-sm">
      {rows.map((row) => (
        <li key={row.id} className="flex flex-wrap justify-between gap-2 border-b border-[var(--color-border)] py-2">
          <span>{row.action}</span>
          <span className="font-mono text-xs text-[var(--color-ink-muted)]" dir="ltr">
            {row.target_ref}
          </span>
          <span className="text-[var(--color-ink-muted)]">{persianDate(row.created_at_utc)}</span>
        </li>
      ))}
    </ul>
  );
}

function ArchivePanel(): React.ReactElement {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function create() {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const body = await api.post<{ archive_id: string; bytes: number }>("/api/management/archive/");
      setMessage(`بایگانی ساخته شد: ${body.archive_id}`);
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure.detail ?? "ساخت بایگانی ناموفق بود." : "ساخت بایگانی ناموفق بود.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-3">
      <p className="text-sm">
        بایگانی شامل پایگاه‌داده، گراف و عکس‌هاست و یک ساعت روی همین محیط می‌ماند. رمزها و نشست‌ها
        در آن نیستند.
      </p>
      <button
        type="button"
        onClick={() => void create()}
        disabled={busy}
        className="justify-self-start min-h-11 rounded-lg bg-[var(--color-ink)] px-6 py-2 text-white disabled:opacity-60"
      >
        {busy ? "در حال ساخت…" : "ساخت بایگانی"}
      </button>
      {message === null ? null : <p role="status" className="text-sm">{message}</p>}
      {error === null ? null : <p role="alert" className="text-[var(--color-danger)]">{error}</p>}
    </div>
  );
}
