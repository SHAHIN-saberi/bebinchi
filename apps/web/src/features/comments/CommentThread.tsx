import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure } from "../../lib/api";
import { COPY, persianDate } from "../../lib/persian";
import { EmptyState, ErrorState } from "../../components/States";
import type { Comment, CommentBatch } from "../../app/types";

const MAX_CODE_POINTS = 1000;

/**
 * Comments inside the detail view (§16.10).
 *
 * Contract:
 *
 * - 10 per batch through the opaque cursor, newest first;
 * - end of list renders the approved sentence, not a spinner that never stops;
 * - a failed batch is retried once automatically, then shows the C-361 text
 *   with a working `تلاش دوباره` button, and manual retries are unlimited;
 * - the composer counts **code points** (matching the server's rule) and
 *   refuses whitespace-only input before spending a request.
 */
export function CommentThread({ titleId }: { titleId: string }): React.ReactElement {
  const [items, setItems] = useState<Comment[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [body, setBody] = useState("");
  const [spoiler, setSpoiler] = useState(false);
  const [submitMessage, setSubmitMessage] = useState<string | null>(null);

  const loadBatch = useCallback(
    async (nextCursor: string | null, attempt = 0): Promise<void> => {
      setLoading(true);
      setFailed(false);
      const url =
        `/api/titles/${titleId}/comments/` +
        (nextCursor === null ? "" : `?cursor=${encodeURIComponent(nextCursor)}`);
      try {
        const batch = await api.get<CommentBatch>(url);
        setItems((previous) => (nextCursor === null ? batch.results : [...previous, ...batch.results]));
        setCursor(batch.next_cursor);
        setHasMore(batch.has_more);
      } catch {
        if (attempt === 0) {
          await loadBatch(nextCursor, 1);
          return;
        }
        setFailed(true);
      } finally {
        setLoading(false);
      }
    },
    [titleId],
  );

  useEffect(() => {
    void loadBatch(null);
  }, [loadBatch]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (body.trim() === "") {
      setSubmitMessage("متن نظر نمی‌تواند خالی باشد.");
      return;
    }
    if (Array.from(body).length > MAX_CODE_POINTS) {
      setSubmitMessage(`متن نظر حداکثر ${MAX_CODE_POINTS} نویسه است.`);
      return;
    }
    try {
      const created = await api.post<Comment>(`/api/titles/${titleId}/comments/`, {
        body,
        contains_spoiler: spoiler,
      });
      setItems((previous) => [created, ...previous]);
      setBody("");
      setSpoiler(false);
      setSubmitMessage("نظرت ثبت شد و بعد از تأیید نمایش داده می‌شود.");
    } catch (failure) {
      if (failure instanceof ApiFailure) {
        setSubmitMessage(failure.fieldMessage("body") ?? failure.detail ?? COPY.commentsLoadFailed);
      }
    }
  }

  const remaining = MAX_CODE_POINTS - Array.from(body).length;

  return (
    <section aria-labelledby="comments-heading" className="grid gap-3 border-t border-[var(--color-border)] pt-4">
      <h3 id="comments-heading" className="font-bold">
        نظرها
      </h3>

      <form onSubmit={submit} className="grid gap-2">
        <label className="grid gap-1">
          <span className="sr-only">متن نظر</span>
          <textarea
            value={body}
            onChange={(event) => setBody(event.target.value)}
            rows={3}
            aria-describedby="comment-help"
            className="rounded-lg border border-[var(--color-border)] p-2"
          />
        </label>
        <div id="comment-help" className="flex flex-wrap items-center justify-between gap-2 text-sm text-[var(--color-ink-muted)]">
          <label className="inline-flex items-center gap-2">
            <input type="checkbox" checked={spoiler} onChange={(event) => setSpoiler(event.target.checked)} />
            <span>حاوی اسپویل است</span>
          </label>
          <span aria-live="polite">{remaining} نویسه باقی مانده</span>
        </div>

        {submitMessage === null ? null : (
          <p role="status" className="text-sm">
            {submitMessage}
          </p>
        )}

        <button
          type="submit"
          className="justify-self-start min-h-11 rounded-lg border border-[var(--color-border)] px-4 py-2"
        >
          ثبت نظر
        </button>
      </form>

      {failed ? (
        <ErrorState message={COPY.commentsLoadFailed} onRetry={() => void loadBatch(cursor)} />
      ) : null}

      {items.length === 0 && !loading && !failed ? <EmptyState message={COPY.emptyComments} /> : null}

      <ul className="grid gap-3">
        {items.map((comment) => (
          <li key={comment.id} className="rounded-lg border border-[var(--color-border)] p-3">
            <div className="mb-1 flex flex-wrap items-center gap-2 text-sm text-[var(--color-ink-muted)]">
              <span>{comment.author.display_name}</span>
              <span aria-hidden="true">·</span>
              <span>{persianDate(comment.created_at_utc)}</span>
              {comment.status === "approved" ? null : (
                <span className="rounded bg-[var(--color-surface-alt)] px-1.5">
                  {comment.status === "pending" ? "در انتظار تأیید" : "ردشده"}
                </span>
              )}
              {comment.contains_spoiler ? (
                <span className="rounded bg-[var(--color-badge-fill)] px-1.5 text-[var(--color-badge-text)]">
                  اسپویل
                </span>
              ) : null}
            </div>
            <p className="whitespace-pre-line">{comment.body}</p>
          </li>
        ))}
      </ul>

      {loading ? (
        <p role="status" className="text-center text-sm text-[var(--color-ink-muted)]">
          در حال بارگذاری…
        </p>
      ) : null}

      {hasMore && !loading && !failed ? (
        <button
          type="button"
          onClick={() => void loadBatch(cursor)}
          className="justify-self-center min-h-11 rounded-lg border border-[var(--color-border)] px-4 py-2"
        >
          نظرهای بیشتر
        </button>
      ) : null}

      {!hasMore && !loading ? (
        <p role="status" className="py-2 text-center text-sm text-[var(--color-ink-muted)]">
          {COPY.emptyComments}
        </p>
      ) : null}
    </section>
  );
}
