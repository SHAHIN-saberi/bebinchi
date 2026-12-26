import type { TitleCard as TitleCardModel } from "../../app/types";
import { AgeBadge, GenreChip } from "../../components/Badge";
import { PosterThumb } from "../../components/PosterThumb";
import { toPersianDigits } from "../../lib/persian";

const CONTENT_TYPE_LABEL: Record<TitleCardModel["content_type"], string> = {
  film: "فیلم",
  series: "سریال",
  animation: "انیمیشن",
};

interface TitleCardProps {
  title: TitleCardModel;
  onSelect: (title: TitleCardModel) => void;
  subtitleNote?: string | null;
  badges?: React.ReactNode;
  actions?: React.ReactNode;
}

/**
 * Rich poster card used on `/home`, `/catalog`, and `/recommendations`.
 */
export function TitleCard({
  title,
  onSelect,
  subtitleNote,
  badges,
  actions,
}: TitleCardProps): React.ReactElement {
  const display = title.title_fa ?? title.title_original;
  const secondary =
    title.title_fa && title.title_en && title.title_fa !== title.title_en
      ? title.title_en
      : !title.title_fa && title.title_en && title.title_en !== title.title_original
        ? title.title_en
        : null;
  const genres = title.genres ?? [];

  return (
    <article className="title-card group flex flex-col overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] shadow-xs transition hover:-translate-y-0.5 hover:shadow-md">
      <button
        type="button"
        onClick={() => onSelect(title)}
        className="flex flex-1 flex-col text-right focus:outline-none"
      >
        <div className="relative aspect-[2/3] w-full overflow-hidden">
          <PosterThumb title={display} posterUrl={title.poster_url} className="h-full w-full" />
          <div className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center justify-between bg-gradient-to-t from-black/75 via-black/35 to-transparent px-2.5 pb-2 pt-8 text-xs text-white">
            <span className="rounded-md bg-black/55 px-2 py-0.5 backdrop-blur-xs">
              {CONTENT_TYPE_LABEL[title.content_type]}
            </span>
            {title.release_year === null ? null : (
              <span className="rounded-md bg-black/55 px-2 py-0.5 font-medium backdrop-blur-xs">
                {toPersianDigits(title.release_year)}
              </span>
            )}
          </div>
        </div>

        <div className="title-card__body flex flex-1 flex-col gap-2 p-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <h3 className="line-clamp-2 text-base font-bold leading-snug text-[var(--color-ink)]">
                {display}
              </h3>
              {secondary === null ? null : (
                <p dir="ltr" className="mt-0.5 truncate text-right text-xs text-[var(--color-ink-muted)]">
                  {secondary}
                </p>
              )}
            </div>
            <AgeBadge band={title.age_band} isFallback={title.age_rating_is_fallback} />
          </div>

          {subtitleNote ? (
            <p className="line-clamp-2 text-xs leading-relaxed text-[var(--color-ink-muted)]">
              {subtitleNote}
            </p>
          ) : null}

          {badges ? <div className="flex flex-wrap gap-1.5">{badges}</div> : null}

          {genres.length === 0 ? null : (
            <div className="mt-auto flex flex-wrap gap-1 pt-1">
              {genres.slice(0, 3).map((genre) => (
                <GenreChip key={genre.key} label={genre.label_fa} />
              ))}
            </div>
          )}
        </div>
      </button>

      {actions === undefined ? null : (
        <div className="border-t border-[var(--color-border)] bg-[var(--color-surface-subtle)]/50 px-3 py-2">
          {actions}
        </div>
      )}
    </article>
  );
}
