import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiFailure } from "../../lib/api";
import { COPY, reasonLabel } from "../../lib/persian";
import { EmptyState, ErrorState, Spinner } from "../../components/States";
import { InfiniteList } from "../../components/InfiniteList";
import { AgeBadge } from "../../components/Badge";
import { monogram } from "../../lib/format";
import { PreviewModal } from "../catalog/PreviewModal";
import type {
  RecommendationBatch,
  RecommendationItem,
  TitleCard,
} from "../../app/types";

/**
 * The recommendation feed (§16.11).
 *
 * Three states the server can return, each mapped to approved copy:
 *
 * - **200 with items** → cards, 10 at a time;
 * - **410** → the snapshot expired; the page silently asks for a fresh one
 *   and shows a toast instead of an error wall;
 * - **503** → no model; the error state with the approved sentence, never an
 *   empty feed that reads as "we have nothing for you".
 *
 * `SHOWN` events are sent once per rendered batch, all sharing the batch's
 * `exposure_id` and zero-based positions. That is what makes a later
 * `SKIPPED` meaningful: the server can prove the card was really displayed.
 */
export function RecommendationsPage(): React.ReactElement {
  const [items, setItems] = useState<RecommendationItem[]>([]);
  const [cards, setCards] = useState<Record<string, TitleCard>>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preview, setPreview] = useState<TitleCard | null>(null);
  const cardsRef = useRef<Record<string, TitleCard>>({});

  const hydrate = useCallback(async (batch: RecommendationBatch) => {
    // Read the ref, not a `cards` closure dependency.  Otherwise every card
    // hydration changes `load`, which retriggers the mount effect and creates
    // the recommendation/detail/recommendation reload loop.
    const missing = batch.results
      .map((item) => item.title_id)
      .filter((id) => !(id in cardsRef.current));
    if (missing.length === 0) return;
    // The feed carries ids only; fetch the cards through the public catalogue
    // detail route so the feed never grows a second, divergent shape.
    const fetched = await Promise.all(
      missing.map((id) =>
        api.get<TitleCard>(`/api/titles/${id}/`).catch(() => null),
      ),
    );
    const next: Record<string, TitleCard> = {};
    for (const card of fetched) {
      if (card !== null) next[card.id] = card;
    }
    setCards((previous) => {
      const combined = { ...previous, ...next };
      cardsRef.current = combined;
      return combined;
    });
  }, []);

  const sendShown = useCallback(async (batch: RecommendationBatch) => {
    if (batch.exposure_id === null || batch.results.length === 0) return;
    const now = new Date();
    const offsetMinutes = -now.getTimezoneOffset();
    const events = batch.results.map((item) => ({
      event_type: "SHOWN",
      title_id: item.title_id,
      exposure_id: batch.exposure_id,
      list_position: item.position,
      surface: "recommendations",
      created_at_utc: now.toISOString(),
      local_date: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
      local_time: `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`,
      utc_offset_minutes: offsetMinutes,
    }));
    // Best effort: a failed impression must never block the feed.
    await api.post<void>("/api/interactions/events/", { events }).catch(() => undefined);
  }, []);

  const load = useCallback(
    async (nextCursor: string | null, retryOn410 = true) => {
      setLoading(true);
      setError(null);
      const url =
        "/api/recommendations/" +
        (nextCursor === null ? "" : `?cursor=${encodeURIComponent(nextCursor)}`);
      try {
        const batch = await api.get<RecommendationBatch>(url);
        setItems((previous) => (nextCursor === null ? batch.results : [...previous, ...batch.results]));
        setCursor(batch.next_cursor);
        setHasMore(batch.has_more);
        void hydrate(batch);
        void sendShown(batch);
      } catch (failure) {
        if (failure instanceof ApiFailure && failure.status === 401) {
          window.location.assign("/login");
          return;
        }
        if (failure instanceof ApiFailure && failure.status === 410 && retryOn410) {
          setNotice(COPY.snapshotExpired);
          await load(null, false);
          return;
        }
        if (failure instanceof ApiFailure && failure.status === 503) {
          setError(COPY.recommenderNotReady);
          return;
        }
        setError(failure instanceof ApiFailure ? failure.detail ?? COPY.notFound : COPY.notFound);
      } finally {
        setLoading(false);
      }
    },
    [hydrate, sendShown],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  return (
    <div className="grid gap-4 py-6">
      <h1 className="text-2xl font-bold">پیشنهادها برای تو</h1>

      {notice === null ? null : (
        <p role="status" className="rounded-lg bg-[var(--color-surface-alt)] p-3 text-sm">
          {notice}
        </p>
      )}

      {error === null ? null : <ErrorState message={error} onRetry={() => void load(null)} />}

      {loading && items.length === 0 && error === null ? <Spinner /> : null}

      <InfiniteList
        label="فهرست پیشنهادها"
        items={items}
        hasMore={hasMore}
        loading={loading}
        onLoadMore={() => void load(cursor)}
        emptyState={
          error === null ? <EmptyState message={COPY.emptyRecommendations} /> : <div />
        }
        endState={COPY.emptyRecommendations}
        renderItem={(item) => {
          const card = cards[item.title_id];
          if (card === undefined) return <div className="h-24 animate-pulse rounded-xl bg-[var(--color-surface-alt)]" />;
          const reasons = item.reason_codes
            .map(reasonLabel)
            .filter((label): label is string => label !== null);
          return (
            <div className="grid gap-2">
              <div className="flex items-start gap-3 rounded-xl border border-[var(--color-border)] p-3">
                <div
                  aria-hidden="true"
                  className="grid size-16 shrink-0 place-items-center rounded-lg bg-[var(--color-surface-alt)] text-2xl font-bold text-[var(--color-ink-muted)]"
                >
                  {monogram(card.title_fa ?? card.title_original)}
                </div>
                <div className="min-w-0 flex-1">
                  <h2 className="truncate font-bold">{card.title_fa ?? card.title_original}</h2>
                  {reasons.length === 0 ? null : (
                    <p className="text-sm text-[var(--color-ink-muted)]">
                      چون {reasons.join("، ")}
                    </p>
                  )}
                </div>
                <AgeBadge band={card.age_band} isFallback={card.age_rating_is_fallback} />
              </div>
              <button
                type="button"
                onClick={() => setPreview(card)}
                className="min-h-11 rounded-lg border border-[var(--color-border)] px-3 py-2 text-sm"
              >
                دیدن جزئیات
              </button>
            </div>
          );
        }}
      />

      <PreviewModal title={preview} onClose={() => setPreview(null)} />
    </div>
  );
}
