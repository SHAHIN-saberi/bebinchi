import { useCallback, useEffect, useRef, useState } from "react";

import type { RecommendationBatch, RecommendationItem, TitleCard as TitleCardModel, TitleDetail } from "../../app/types";
import { InfiniteList } from "../../components/InfiniteList";
import { EmptyState, ErrorState, Spinner } from "../../components/States";
import { api, ApiFailure } from "../../lib/api";
import {
  type InteractionEventType,
  localClockFields,
  sendInteractionEvent,
  submitRating,
} from "../../lib/events";
import { COPY, reasonLabel, toPersianDigits } from "../../lib/persian";
import { PreviewModal } from "../catalog/PreviewModal";
import { TitleCard } from "../catalog/TitleCard";

interface CardFeedback {
  reaction?: InteractionEventType;
  rating?: number;
  dismissed?: boolean;
  notice?: string;
}

const SCORE_LABEL: Record<RecommendationItem["score_bucket"], string> = {
  high: "تطابق بسیار بالا",
  medium: "تطابق خوب",
  low: "کشف تازه",
};

/**
 * Recommendation feed (§16.10):
 *  - loads /api/recommendations/ + hydrates /api/titles/<id>/ once per batch;
 *  - records one SHOWN batch for each exposed recommendation batch;
 *  - provides interactive Like / Save / Watched / Skip and 1-10 rating controls.
 */
export function RecommendationsPage(): React.ReactElement {
  const [items, setItems] = useState<RecommendationItem[]>([]);
  const [cards, setCards] = useState<Record<string, TitleDetail>>({});
  const cardsRef = useRef<Record<string, TitleDetail>>({});
  const [feedback, setFeedback] = useState<Record<string, CardFeedback>>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exposureId, setExposureId] = useState<string | null>(null);
  const [modelVersion, setModelVersion] = useState<string | null>(null);
  const [selected, setSelected] = useState<TitleCardModel | null>(null);

  const loadBatch = useCallback(async (nextCursor: string | null) => {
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
      setExposureId(batch.exposure_id);
      setModelVersion(batch.model_version);

      const clock = localClockFields();
      const missingIds = batch.results
        .map((row) => row.title_id)
        .filter((id) => cardsRef.current[id] === undefined);

      const loadedEntries = await Promise.all(
        missingIds.map(async (id) => {
          try {
            return [id, await api.get<TitleDetail>(`/api/titles/${id}/`)] as const;
          } catch {
            return [id, null] as const;
          }
        }),
      );

      setCards((previous) => {
        const next = { ...previous };
        for (const [id, detail] of loadedEntries) {
          if (detail !== null) {
            next[id] = detail;
            cardsRef.current[id] = detail;
          }
        }
        return next;
      });

      if (batch.results.length > 0 && batch.exposure_id !== null) {
        void api
          .post("/api/interactions/events/", {
            events: batch.results.map((item) => ({
              event_type: "SHOWN",
              title_id: item.title_id,
              exposure_id: batch.exposure_id,
              list_position: item.position,
              surface: "recommendations",
              ...clock,
            })),
          })
          .catch(() => undefined);
      }
    } catch (failure) {
      if (failure instanceof ApiFailure) {
        setError(failure.detail ?? COPY.recommenderNotReady);
      } else {
        setError(COPY.recommenderNotReady);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBatch(null);
  }, [loadBatch]);

  function refreshFeed() {
    setItems([]);
    setFeedback({});
    setCursor(null);
    setHasMore(true);
    void loadBatch(null);
  }

  async function react(titleId: string, eventType: InteractionEventType, position: number, msg: string) {
    setFeedback((prev) => ({
      ...prev,
      [titleId]: {
        ...prev[titleId],
        reaction: eventType,
        dismissed: eventType === "DISLIKED" || eventType === "SKIPPED",
        notice: msg,
      },
    }));
    try {
      await sendInteractionEvent({
        eventType,
        titleId,
        surface: "recommendations",
        exposureId,
        listPosition: position,
      });
    } catch {
      setFeedback((prev) => ({
        ...prev,
        [titleId]: { ...prev[titleId], dismissed: false, notice: "خطا در ثبت واکنش" },
      }));
    }
  }

  async function rate(titleId: string, value: number) {
    setFeedback((prev) => ({
      ...prev,
      [titleId]: {
        ...prev[titleId],
        rating: value,
        notice: `امتیاز ${toPersianDigits(value)} از ۱۰ ثبت شد`,
      },
    }));
    try {
      await submitRating(titleId, value);
    } catch {
      setFeedback((prev) => ({
        ...prev,
        [titleId]: { ...prev[titleId], notice: "خطا در ثبت امتیاز" },
      }));
    }
  }

  const visibleItems = items.filter((item) => !feedback[item.title_id]?.dismissed);

  return (
    <div className="grid gap-6">
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--color-border)] bg-gradient-to-l from-[var(--color-accent-soft)] via-[var(--color-surface)] to-[var(--color-surface)] p-5">
        <div className="grid gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-extrabold">پیشنهادها برای تو</h1>
            {modelVersion ? (
              <span className="rounded-full bg-[var(--color-surface)] px-2.5 py-0.5 text-xs font-semibold text-[var(--color-accent)]">
                مدل فعال: {modelVersion}
              </span>
            ) : null}
          </div>
          <p className="text-sm text-[var(--color-ink-muted)]">
            با هر لایک، امتیاز یا ذخیره روی کارت‌ها، رتبه‌بندی مرحلهٔ اول (LightFM) و مرحلهٔ دوم (LightGCN) با سلیقهٔ تو تطبیق پیدا می‌کند.
          </p>
        </div>

        <button
          type="button"
          onClick={refreshFeed}
          disabled={loading}
          className="min-h-10 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2 text-sm font-bold text-[var(--color-ink)] shadow-2xs transition hover:bg-[var(--color-surface-subtle)] disabled:opacity-60"
        >
          ↻ پیشنهادهای تازه
        </button>
      </section>

      {error === null ? null : (
        <ErrorState message={error} onRetry={() => void loadBatch(cursor)} />
      )}
      {loading && items.length === 0 ? <Spinner /> : null}

      <InfiniteList
        label="پیشنهادها"
        listClassName="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3"
        items={visibleItems}
        hasMore={hasMore}
        loading={loading}
        onLoadMore={() => {
          if (!loading && hasMore && cursor !== null) void loadBatch(cursor);
        }}
        emptyState={<EmptyState message={COPY.emptyRecommendations} />}
        endState={<span className="text-sm">{COPY.emptyRecommendations}</span>}
        renderItem={(item) => {
          const card = cards[item.title_id];
          if (card === undefined) {
            return (
              <div
                aria-hidden="true"
                className="h-72 animate-pulse rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-subtle)]"
              />
            );
          }

          const reasons = item.reason_codes
            .map(reasonLabel)
            .filter((label): label is string => label !== null);
          const cardState = feedback[item.title_id];
          const teaser = card.synopsis_fa ?? card.synopsis_en ?? null;

          return (
            <TitleCard
              title={card}
              subtitleNote={teaser}
              onSelect={(selectedCard) => {
                setSelected(selectedCard);
                void sendInteractionEvent({
                  eventType: "CLICKED",
                  titleId: selectedCard.id,
                  surface: "recommendations",
                  exposureId,
                  listPosition: item.position,
                }).catch(() => undefined);
              }}
              badges={
                <>
                  <span className="rounded-full bg-[var(--color-accent-soft)] px-2.5 py-0.5 text-xs font-semibold text-[var(--color-accent)]">
                    {SCORE_LABEL[item.score_bucket]}
                  </span>
                  {reasons.map((label) => (
                    <span
                      key={label}
                      className="rounded-full border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-ink-muted)]"
                    >
                      {label}
                    </span>
                  ))}
                </>
              }
              actions={
                <div className="grid gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {(
                      [
                        ["LIKED", "❤️ پسندیدم", "در لیست علاقه‌مندی ثبت شد"],
                        ["SAVED", "🔖 ذخیره", "ذخیره شد"],
                        ["COMPLETED", "👁 دیدم", "به‌عنوان دیده‌شده ثبت شد"],
                        ["SKIPPED", "✕ رد", "از فهرست کنار گذاشته شد"],
                      ] as Array<[InteractionEventType, string, string]>
                    ).map(([evtType, label, notice]) => {
                      const isActive = cardState?.reaction === evtType;
                      return (
                        <button
                          key={evtType}
                          type="button"
                          onClick={() => void react(item.title_id, evtType, item.position, notice)}
                          className={`rounded-lg border px-2 py-1 text-xs font-medium transition ${
                            isActive
                              ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:bg-[var(--color-surface-subtle)]"
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1">
                      <span className="text-[11px] text-[var(--color-ink-muted)]">امتیاز:</span>
                      {[2, 4, 6, 8, 10].map((val) => (
                        <button
                          key={val}
                          type="button"
                          onClick={() => void rate(item.title_id, val)}
                          aria-label={`امتیاز ${val} به ${card.title_fa ?? card.title_original}`}
                          className={`h-6 w-6 rounded border text-[11px] font-bold transition ${
                            cardState?.rating === val
                              ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-[var(--color-ink)]"
                          }`}
                        >
                          {toPersianDigits(val)}
                        </button>
                      ))}
                    </div>

                    {cardState?.notice ? (
                      <span role="status" className="text-[11px] font-medium text-[var(--color-accent)]">
                        {cardState.notice}
                      </span>
                    ) : null}
                  </div>
                </div>
              }
            />
          );
        }}
      />

      <PreviewModal
        title={selected}
        exposureId={exposureId}
        surface="recommendations"
        onClose={() => setSelected(null)}
        onSelectSimilar={(sim) => setSelected(sim)}
      />
    </div>
  );
}
