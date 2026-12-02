import { AgeBadge, GenreChip } from "../../components/Badge";
import { monogram } from "../../lib/format";
import { toPersianDigits } from "../../lib/persian";
import type { TitleCard as TitleCardData } from "../../app/types";

interface Props {
  title: TitleCardData;
  onOpen: (title: TitleCardData) => void;
}

/**
 * One catalogue/recommendation card.
 *
 * The poster slot is a **monogram tile**, not a placeholder image: §16.10 says
 * `poster_url` is always `null` in V1, and a remote placeholder would make
 * every card fire a third-party request. The tile is decorative, so it is
 * `aria-hidden`; the title itself carries the information.
 */
export function TitleCard({ title, onOpen }: Props): React.ReactElement {
  const display = title.title_fa ?? title.title_original;

  return (
    <article className="flex h-full w-full flex-col gap-3 rounded-xl border border-[var(--color-border)] p-3 text-start hover:bg-[var(--color-surface-alt)]">
      <div className="flex items-start gap-3">
        <div
          aria-hidden="true"
          className="grid size-16 shrink-0 place-items-center rounded-lg bg-[var(--color-surface-alt)] text-2xl font-bold text-[var(--color-ink-muted)]"
        >
          {monogram(display)}
        </div>

        <div className="min-w-0 flex-1">
          <h3 className="truncate font-bold">{display}</h3>
          <p className="text-sm text-[var(--color-ink-muted)]" dir="auto">
            {title.title_original}
            {title.release_year === null ? "" : ` · ${toPersianDigits(title.release_year)}`}
          </p>
        </div>

        <AgeBadge band={title.age_band} isFallback={title.age_rating_is_fallback} />
      </div>

      {title.genres.length === 0 ? null : (
        <ul className="flex flex-wrap gap-1" aria-label="ژانرها">
          {title.genres.slice(0, 4).map((genre) => (
            <li key={genre.key}>
              <GenreChip label={genre.label_fa} />
            </li>
          ))}
        </ul>
      )}

      <button
        type="button"
        onClick={() => onOpen(title)}
        className="mt-auto min-h-11 rounded-lg border border-[var(--color-border)] px-3 py-2 text-sm font-medium"
      >
        دیدن جزئیات
      </button>
    </article>
  );
}
