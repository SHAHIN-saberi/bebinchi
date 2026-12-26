import { useEffect, useState } from "react";

import type { TitleCard as TitleCardModel, TitleDetail } from "../../app/types";
import { AgeBadge, GenreChip } from "../../components/Badge";
import { Modal } from "../../components/Modal";
import { PosterThumb } from "../../components/PosterThumb";
import { ErrorState, Spinner } from "../../components/States";
import { api, ApiFailure } from "../../lib/api";
import { type InteractionEventType, sendInteractionEvent, submitRating } from "../../lib/events";
import { COPY, toPersianDigits } from "../../lib/persian";
import { useOptionalAuth } from "../auth/AuthProvider";
import { CommentThread } from "../comments/CommentThread";

interface PreviewModalProps {
  title: TitleCardModel | null;
  exposureId?: string | null;
  surface?: "recommendations" | "catalog";
  onClose: () => void;
  onSelectSimilar?: (similar: TitleCardModel) => void;
}

const CONTENT_TYPE_LABEL: Record<TitleCardModel["content_type"], string> = {
  film: "فیلم",
  series: "سریال",
  animation: "انیمیشن",
};

/**
 * Rich title detail modal showing full metadata, poster, Persian/English
 * synopsis, interactive reactions/1-10 rating, credits, clickable similar
 * titles, and comments immediately on open.
 */
export function PreviewModal({
  title,
  exposureId = null,
  surface = "catalog",
  onClose,
  onSelectSimilar,
}: PreviewModalProps): React.ReactElement {
  const auth = useOptionalAuth();
  const profile = auth?.profile ?? null;
  const [detail, setDetail] = useState<TitleDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [activeReaction, setActiveReaction] = useState<InteractionEventType | null>(null);
  const [userRating, setUserRating] = useState<number | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  useEffect(() => {
    if (title === null) {
      setDetail(null);
      setFailed(null);
      return;
    }
    setActiveReaction(null);
    setUserRating(null);
    setFeedbackMsg(null);
    let cancelled = false;
    setLoading(true);
    setFailed(null);
    void api
      .get<TitleDetail>(`/api/titles/${title.id}/`)
      .then((payload) => {
        if (!cancelled) setDetail(payload);
      })
      .catch((failure: unknown) => {
        if (cancelled) return;
        setFailed(
          failure instanceof ApiFailure && failure.detail
            ? failure.detail
            : COPY.commentsLoadFailed,
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [title]);

  const heading = title ? (title.title_fa ?? title.title_original) : "";
  const canInteract = profile?.personalization_opt_in === true;

  async function handleEvent(eventType: InteractionEventType, label: string) {
    if (!title || !canInteract) return;
    setActiveReaction(eventType);
    setFeedbackMsg("در حال ثبت…");
    try {
      await sendInteractionEvent({
        eventType,
        titleId: title.id,
        surface,
        exposureId,
      });
      setFeedbackMsg(`«${label}» ثبت شد و در پیشنهادهای بعدی اثر می‌گذارد.`);
    } catch {
      setFeedbackMsg("ثبت بازخورد ناموفق بود.");
    }
  }

  async function handleRate(value: number) {
    if (!title || !canInteract) return;
    setUserRating(value);
    setFeedbackMsg("در حال ثبت امتیاز…");
    try {
      await submitRating(title.id, value);
      setFeedbackMsg(`امتیاز ${toPersianDigits(value)} از ۱۰ ثبت شد.`);
    } catch {
      setFeedbackMsg("ثبت امتیاز ناموفق بود.");
    }
  }

  return (
    <Modal open={title !== null} title={heading} onClose={onClose}>
      {title === null ? null : (
        <div className="grid gap-5">
          {loading && detail === null ? <Spinner /> : null}
          {failed === null ? null : <ErrorState message={failed} />}

          {detail === null ? null : (
            <>
              <div className="flex flex-col gap-4 sm:flex-row">
                <div className="mx-auto w-36 shrink-0 overflow-hidden rounded-xl border border-[var(--color-border)] sm:mx-0 sm:w-44">
                  <div className="aspect-[2/3] w-full">
                    <PosterThumb
                      title={heading}
                      posterUrl={detail.poster_url}
                      className="h-full w-full"
                    />
                  </div>
                </div>

                <div className="flex flex-1 flex-col gap-3">
                  {detail.title_en && detail.title_en !== heading ? (
                    <p dir="ltr" className="text-right text-sm font-medium text-[var(--color-ink-muted)]">
                      {detail.title_en}
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-2">
                    <AgeBadge band={detail.age_band} isFallback={detail.age_rating_is_fallback} />
                    <span className="rounded-full bg-[var(--color-surface-subtle)] px-2.5 py-0.5 text-sm font-medium">
                      {CONTENT_TYPE_LABEL[detail.content_type]}
                    </span>
                    {detail.release_year === null ? null : (
                      <span className="rounded-full border border-[var(--color-border)] px-2.5 py-0.5 text-sm">
                        سال {toPersianDigits(detail.release_year)}
                      </span>
                    )}
                    {detail.runtime_minutes === null ? null : (
                      <span className="rounded-full border border-[var(--color-border)] px-2.5 py-0.5 text-sm">
                        {toPersianDigits(detail.runtime_minutes)} دقیقه
                      </span>
                    )}
                  </div>

                  {detail.age_warning_fa ? (
                    <p className="text-xs font-medium text-[var(--color-badge-text)]">
                      {detail.age_warning_fa}
                    </p>
                  ) : null}

                  {(detail.genres ?? []).length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {detail.genres.map((genre) => (
                        <GenreChip key={genre.key} label={genre.label_fa} />
                      ))}
                    </div>
                  ) : null}

                  {(detail.moods ?? []).length > 0 ? (
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <span className="font-semibold text-[var(--color-ink-muted)]">حال‌وهوا:</span>
                      {detail.moods.map((mood) => (
                        <span
                          key={mood.key}
                          className="rounded-full bg-[var(--color-accent-soft)] px-2.5 py-0.5 font-medium text-[var(--color-ink)]"
                        >
                          {mood.label_fa}
                        </span>
                      ))}
                    </div>
                  ) : null}

                  {detail.synopsis_fa ? (
                    <p className="text-sm leading-7 text-[var(--color-ink)]">{detail.synopsis_fa}</p>
                  ) : detail.synopsis_en ? (
                    <div className="rounded-xl bg-[var(--color-surface-subtle)] p-3">
                      <p className="mb-1 text-xs font-semibold text-[var(--color-ink-muted)]">
                        معرفی اثر (انگلیسی):
                      </p>
                      <p dir="ltr" className="text-left text-sm leading-relaxed text-[var(--color-ink)]">
                        {detail.synopsis_en}
                      </p>
                    </div>
                  ) : (
                    <p className="text-sm text-[var(--color-ink-muted)]">
                      توضیحی برای این اثر ثبت نشده است.
                    </p>
                  )}
                </div>
              </div>

              {canInteract ? (
                <section className="grid gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-subtle)]/60 p-3.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="ml-1 text-xs font-bold text-[var(--color-ink-muted)]">
                      واکنش سریع:
                    </span>
                    {(
                      [
                        ["LIKED", "❤️ پسندیدم"],
                        ["SAVED", "🔖 ذخیره"],
                        ["COMPLETED", "👁 دیدم"],
                        ["DISLIKED", "👎 دوست نداشتم"],
                      ] as Array<[InteractionEventType, string]>
                    ).map(([type, label]) => {
                      const active = activeReaction === type;
                      return (
                        <button
                          key={type}
                          type="button"
                          onClick={() => void handleEvent(type, label)}
                          className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                            active
                              ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:bg-[var(--color-surface-subtle)]"
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="ml-2 text-xs font-bold text-[var(--color-ink-muted)]">
                      امتیاز تو (۱ تا ۱۰):
                    </span>
                    {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((val) => (
                      <button
                        key={val}
                        type="button"
                        onClick={() => void handleRate(val)}
                        aria-label={`امتیاز ${val}`}
                        className={`h-8 w-8 rounded-lg border text-xs font-bold transition ${
                          userRating === val
                            ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                            : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-[var(--color-ink)]"
                        }`}
                      >
                        {toPersianDigits(val)}
                      </button>
                    ))}
                  </div>

                  {feedbackMsg === null ? null : (
                    <p role="status" className="text-xs font-medium text-[var(--color-ink)]">
                      {feedbackMsg}
                    </p>
                  )}
                </section>
              ) : null}

              <div className="grid gap-3 border-t border-[var(--color-border)] pt-4 sm:grid-cols-2">
                <div>
                  <h3 className="mb-1.5 text-sm font-bold text-[var(--color-ink)]">کارگردان</h3>
                  {(detail.directors ?? []).length === 0 ? (
                    <p className="text-sm text-[var(--color-ink-muted)]">اطلاعاتی ثبت نشده است.</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {detail.directors.map((person) => (
                        <span
                          key={person.person_id}
                          className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1 text-xs font-medium"
                        >
                          {person.name || "نامشخص"}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <h3 className="mb-1.5 text-sm font-bold text-[var(--color-ink)]">
                    بازیگران و صداپیشگان
                  </h3>
                  {(detail.cast ?? []).length === 0 ? (
                    <p className="text-sm text-[var(--color-ink-muted)]">اطلاعاتی ثبت نشده است.</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {detail.cast.slice(0, 12).map((person) => (
                        <span
                          key={`${person.person_id}-${person.role}`}
                          className="rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-xs"
                        >
                          {person.name || "نامشخص"}
                          {person.role === "voice_actor" ? " (صداپیشه)" : ""}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {(detail.advisories ?? []).length > 0 ? (
                <dl className="flex flex-wrap gap-2 text-xs">
                  {detail.advisories.map((advisory) => (
                    <div
                      key={advisory.key}
                      className="rounded-lg border border-[var(--color-border)] px-2.5 py-1"
                    >
                      <dt className="inline font-semibold">{advisory.label_fa}: </dt>
                      <dd className="inline">{advisory.presence_label_fa}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}

              {detail.series ? (
                <p className="text-sm">
                  <span className="font-semibold">مجموعه: </span>
                  {detail.series.series_title}
                </p>
              ) : null}

              {(detail.similar ?? []).length > 0 ? (
                <div className="grid gap-2 border-t border-[var(--color-border)] pt-4">
                  <h3 className="text-sm font-bold">آثار مشابه در گراف</h3>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                    {detail.similar.slice(0, 6).map((item) => {
                      const simTitle = item.title_fa ?? item.title_original;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() =>
                            onSelectSimilar?.({
                              id: item.id,
                              title_fa: item.title_fa,
                              title_original: item.title_original,
                              title_en: null,
                              content_type: detail.content_type,
                              animation_subtype: null,
                              release_year: item.release_year,
                              age_band: item.age_band,
                              age_rating_is_fallback: false,
                              genres: [],
                              poster_url: item.poster_url ?? null,
                            })
                          }
                          className="flex items-center gap-2 rounded-xl border border-[var(--color-border)] p-2 text-right transition hover:bg-[var(--color-surface-subtle)]"
                        >
                          <div className="h-12 w-9 shrink-0 overflow-hidden rounded-md">
                            <PosterThumb
                              title={simTitle}
                              posterUrl={item.poster_url ?? null}
                              className="h-full w-full"
                            />
                          </div>
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-xs font-bold">{simTitle}</p>
                            {item.release_year === null ? null : (
                              <p className="text-[11px] text-[var(--color-ink-muted)]">
                                {toPersianDigits(item.release_year)}
                              </p>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}

              <CommentThread titleId={title.id} />
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
