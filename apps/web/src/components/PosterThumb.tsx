import { useEffect, useState } from "react";

import { classNames, monogram } from "../lib/format";

interface PosterThumbProps {
  title: string;
  posterUrl: string | null;
  className?: string;
}

/**
 * Same-origin cached poster with graceful warm monogram fallback (§16.10).
 */
export function PosterThumb({ title, posterUrl, className }: PosterThumbProps): React.ReactElement {
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [posterUrl]);

  if (posterUrl && !broken) {
    return (
      <div
        className={classNames(
          "relative overflow-hidden bg-[var(--color-surface-subtle)]",
          className,
        )}
      >
        <img
          src={posterUrl}
          alt={title}
          loading="lazy"
          onError={() => setBroken(true)}
          className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
        />
      </div>
    );
  }

  return (
    <div className={classNames("title-card__poster", className)} aria-hidden="true">
      <span className="poster-monogram">{monogram(title)}</span>
      <span className="poster-wordmark">ببین‌چی</span>
    </div>
  );
}
