import { ageBandLabel, COPY } from "../lib/persian";
import { classNames } from "../lib/format";

interface AgeBadgeProps {
  band: string;
  isFallback: boolean;
}

/**
 * Age badge (C-495).
 *
 * The band text is always present; the warning icon never stands alone, and
 * the fallback warning is the accessible explanation rather than a colour.
 * The palette is the measured one: #A16207 outline (4.47:1 on #F3F4F6) and
 * #78350F text (8.15:1). `aria-label` spells out the fallback in words so a
 * screen-reader user gets the same caveat a sighted user reads.
 */
export function AgeBadge({ band, isFallback }: AgeBadgeProps): React.ReactElement {
  const label = ageBandLabel(band);
  const description = isFallback
    ? `${label}، ${COPY.ageFallbackWarning}`
    : label;

  return (
    <span
      role="img"
      aria-label={description}
      title={isFallback ? COPY.ageFallbackWarning : undefined}
      className={classNames(
        "inline-flex min-h-6 items-center gap-1 rounded-md border-2 px-1.5",
        "text-sm font-medium",
        "border-[var(--color-badge-outline)]",
        "bg-[var(--color-badge-fill)]",
        "text-[var(--color-badge-text)]",
      )}
    >
      {isFallback ? <WarningTriangle /> : null}
      <span aria-hidden="true">{label}</span>
    </span>
  );
}

function WarningTriangle(): React.ReactElement {
  /* 16×16 glyph inside a 20px box, 1.5px stroke, currentColor (C-495). */
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      width="20"
      height="20"
      viewBox="0 0 20 20"
      className="shrink-0"
    >
      <path
        d="M10 3.5 17 16H3L10 3.5Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
      <path d="M10 8v3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="10" cy="13.6" r="0.9" fill="currentColor" />
    </svg>
  );
}

export function GenreChip({ label }: { label: string }): React.ReactElement {
  return (
    <span className="rounded-full border border-[var(--color-border)] px-2 py-0.5 text-sm text-[var(--color-ink-muted)]">
      {label}
    </span>
  );
}
