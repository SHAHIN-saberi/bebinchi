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
    <article className="title-card">
      <div className="title-card__poster" aria-hidden="true">
        <span className="poster-orbit" />
        <span className="poster-monogram">{monogram(display)}</span>
        <span className="poster-wordmark">ببین‌چی</span>
      </div>
      <div className="title-card__body">
        <div className="title-card__heading">
          <div className="min-w-0">
            <h3 className="title-card__title">{display}</h3>
            <p className="title-card__meta" dir="auto">
              {title.title_original}
              {title.release_year === null ? "" : ` · ${toPersianDigits(title.release_year)}`}
            </p>
          </div>
          <AgeBadge band={title.age_band} isFallback={title.age_rating_is_fallback} />
        </div>

        {title.genres.length === 0 ? null : (
          <ul className="title-card__genres" aria-label="ژانرها">
            {title.genres.slice(0, 4).map((genre) => (
              <li key={genre.key}><GenreChip label={genre.label_fa} /></li>
            ))}
          </ul>
        )}

        <button type="button" onClick={() => onOpen(title)} className="title-card__action">
          دیدن جزئیات <span aria-hidden="true">←</span>
        </button>
      </div>
    </article>
  );
}
