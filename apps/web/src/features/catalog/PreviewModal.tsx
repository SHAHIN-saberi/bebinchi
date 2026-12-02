import { useEffect, useState } from "react";

import { Modal } from "../../components/Modal";
import { AgeBadge, GenreChip } from "../../components/Badge";
import { Spinner } from "../../components/States";
import { api, ApiFailure } from "../../lib/api";
import { COPY, toPersianDigits } from "../../lib/persian";
import { CommentThread } from "../comments/CommentThread";
import type { TitleCard, TitleDetail } from "../../app/types";

interface Props {
  title: TitleCard | null;
  onClose: () => void;
}

/**
 * Preview → detail two-step (§16.11).
 *
 * The modal opens instantly with the card data the list already holds, then
 * fetches the detail payload. That keeps the interaction snappy while still
 * loading advisories, moods, and comments only when someone actually looks.
 *
 * The visible title of the modal changes between the two steps, and the copy
 * for going back is the approved «بازگردشت به پیشنمایش» — the odd-looking
 * spelling is intentional user copy, not a typo to fix.
 */
export function PreviewModal({ title, onClose }: Props): React.ReactElement | null {
  const [detail, setDetail] = useState<TitleDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    if (title === null) {
      setDetail(null);
      setExpanded(false);
      setError(null);
      return;
    }
    setDetail(null);
    setError(null);
    const controller = new AbortController();
    void api
      .get<TitleDetail>(`/api/titles/${title.id}/`, controller.signal)
      .then(setDetail)
      .catch((failure: unknown) => {
        if (failure instanceof ApiFailure) setError(failure.detail ?? COPY.notFound);
      });
    return () => controller.abort();
  }, [title]);

  if (title === null) return null;

  const display = title.title_fa ?? title.title_original;
  const heading = expanded ? display : `پیش‌نمایش: ${display}`;

  return (
    <Modal open title={heading} onClose={onClose}>
      <div className="grid gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <AgeBadge band={title.age_band} isFallback={title.age_rating_is_fallback} />
          <span className="text-sm text-[var(--color-ink-muted)]" dir="auto">
            {title.title_original}
            {title.release_year === null ? "" : ` · ${toPersianDigits(title.release_year)}`}
          </span>
        </div>

        {title.age_rating_is_fallback ? (
          <p className="text-sm text-[var(--color-badge-text)]">{COPY.ageFallbackWarning}</p>
        ) : null}

        {detail === null && error === null ? <Spinner /> : null}
        {error === null ? null : <p role="alert">{error}</p>}

        {detail === null ? null : (
          <>
            {detail.synopsis_fa === null ? null : (
              <p className="leading-8">{detail.synopsis_fa}</p>
            )}

            {expanded ? (
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                {detail.directors.length === 0 ? null : (
                  <>
                    <dt className="text-[var(--color-ink-muted)]">کارگردان</dt>
                    <dd>{detail.directors.map((person) => person.name).join("، ")}</dd>
                  </>
                )}
                {detail.cast.length === 0 ? null : (
                  <>
                    <dt className="text-[var(--color-ink-muted)]">بازیگران</dt>
                    <dd>{detail.cast.slice(0, 6).map((person) => person.name).join("، ")}</dd>
                  </>
                )}
                {detail.moods.length === 0 ? null : (
                  <>
                    <dt className="text-[var(--color-ink-muted)]">حال‌وهوا</dt>
                    <dd>{detail.moods.map((mood) => mood.label_fa).join("، ")}</dd>
                  </>
                )}
                {detail.series === null ? null : (
                  <>
                    <dt className="text-[var(--color-ink-muted)]">سریال</dt>
                    <dd>{detail.series.series_title}</dd>
                  </>
                )}
              </dl>
            ) : null}

            {expanded && detail.advisories.length > 0 ? (
              <section aria-labelledby="advisories-heading" className="grid gap-2">
                <h3 id="advisories-heading" className="font-bold">
                  هشدارهای محتوا
                </h3>
                <ul className="grid gap-1 text-sm">
                  {detail.advisories.map((advisory) => (
                    <li key={advisory.key} className="flex justify-between gap-3">
                      <span>{advisory.label_fa}</span>
                      <span className="text-[var(--color-ink-muted)]">
                        {advisory.presence_label_fa}
                        {advisory.severity === null ? "" : ` · شدت ${toPersianDigits(advisory.severity)}`}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}

            {detail.similar.length === 0 ? null : (
              <section aria-labelledby="similar-heading" className="grid gap-2">
                <h3 id="similar-heading" className="font-bold">
                  شبیه این
                </h3>
                <ul className="flex flex-wrap gap-2">
                  {detail.similar.map((item) => (
                    <li key={item.id}>
                      <GenreChip label={item.title_fa ?? item.title_original} />
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setExpanded((value) => !value)}
                aria-expanded={expanded}
                className="min-h-11 rounded-lg border border-[var(--color-border)] px-4 py-2"
              >
                {expanded ? COPY.backToPreview : COPY.openDetails}
              </button>
            </div>

            {expanded ? <CommentThread titleId={title.id} /> : null}
          </>
        )}
      </div>
    </Modal>
  );
}
