/** Small presentation helpers shared by more than one feature. */

/**
 * First grapheme of a string.
 *
 * `Intl.Segmenter` is the only correct way to walk grapheme clusters; slicing
 * by code point splits "e" + U+0301 into two glyphs and by code unit splits
 * an astral character into two lone surrogates. The fallback keeps the module
 * usable in a runtime without the segmenter (old Safari), where code-point
 * slicing is the best available approximation.
 */
function firstGrapheme(value: string): string {
  if (typeof Intl !== "undefined" && "Segmenter" in Intl) {
    const segmenter = new Intl.Segmenter("fa", { granularity: "grapheme" });
    for (const { segment } of segmenter.segment(value)) return segment;
    return "؟";
  }
  return Array.from(value)[0] ?? "؟";
}

export function monogram(title: string): string {
  /**
   * The neutral tile that replaces a poster (V1 has no approved image source).
   * Persian letter shaping matters: take the first *grapheme*, not the first
   * code unit, so an emoji or a combining mark cannot split a glyph.
   *
   * Digit-initial titles such as «۱۹۱۷» keep their digit; a Latin initial is
   * upper-cased so a tile reads as a word, not a stray letter.
   */
  const trimmed = title.trim();
  if (trimmed.length === 0) return "؟";
  const first = firstGrapheme(trimmed);
  const upper = first.toUpperCase();
  return upper.length > 0 ? upper : "؟";
}

export function classNames(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export function pluralComment(count: number): string {
  if (count === 0) return "بدون نظر";
  if (count === 1) return "یک نظر";
  return `${count} نظر`;
}
