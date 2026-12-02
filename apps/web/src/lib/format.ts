/** Small presentation helpers shared by more than one feature. */

export function monogram(title: string): string {
  /**
   * The neutral tile that replaces a poster (V1 has no approved image source).
   * Persian letter shaping matters: take the first *grapheme*, not the first
   * code unit, so an emoji or a combining mark cannot split a glyph.
   */
  const trimmed = title.trim();
  if (trimmed.length === 0) return "؟";
  const first = Array.from(trimmed)[0] ?? "؟";
  return first.toUpperCase().length > 0 ? first : "؟";
}

export function classNames(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export function pluralComment(count: number): string {
  if (count === 0) return "بدون نظر";
  if (count === 1) return "یک نظر";
  return `${count} نظر`;
}
