/**
 * Approved copy (§16.11) and the two number formats the UI needs.
 *
 * Every user-facing string that the specification fixes lives here, once.
 * Components import from this module; no component inlines a Persian string
 * that the decisions pinned, which is what makes a copy change a one-file
 * change instead of a search.
 */

export const COPY = {
  emptyRecommendations: "فعلا نمیدونم دیگه چی بهت پیشنهاد بدم.....",
  emptyComments: "دیگه نظری نداریم... خودت نظری نداری؟",
  closePreview: "بستن پیشنمایش",
  openDetails: "دیدن جزئیات",
  backToPreview: "بازگردشت به پیشنمایش",
  rateLimited: "درخواست شما موقتاً محدود شده است. لطفاً بعد از پایان زمان انتظار دوباره تلاش کنید.",
  loginFailed: "ایمیل یا رمز عبور درست نیست.",
  recommenderNotReady: "سامانهی پیشنهاد هنوز آماده نیست.",
  snapshotExpired: "فهرست پیشنهادها منقضی شده است.",
  commentsLoadFailed: "دریافت نظرها ناموفق بود. دوباره تلاش کن.",
  retry: "تلاش دوباره",
  ageFallbackWarning: "ممکن است رده\u200cبندی سنی دقیق نباشد",
  maintenance: "سامانه موقتاً در حال بهروزرسانی است. کمی بعد دوباره تلاش کن.",
  unknownUser: "کاربر",
  emailTaken: "این ایمیل قبلاً ثبت شده است.",
  ageUnassessed: "نامشخص",
  notFound: "موردی پیدا نشد.",
  forbidden: "اجازهی این کار را ندارید.",
} as const;

/** Machine `reason_codes` → the Persian phrase shown on a card (§16.10). */
const REASON_LABELS: Record<string, string> = {
  popular: "محبوب بین کاربران",
  stage1_only: "بر اساس سلیقه‌ی تو",
  tense: "پرتنش",
  melancholic: "مالیخولیایی",
  hopeful: "امیدوارکننده",
  warm: "گرم و صمیمی",
  dark: "تاریک",
  playful: "بازیگوش",
  dreamlike: "رؤیاگون",
  visceral: "تکان‌دهنده",
  shared_director: "کارگردان مشترک با علاقه‌مندی‌های شما",
  shared_actor: "بازیگر مشترک با علاقه‌مندی‌های شما",
  shared_voice_actor: "صداپیشهٔ مشترک با علاقه‌مندی‌های شما",
  shared_series: "همان مجموعه با یکی از آثار مثبت شما",
  shared_genre: "ژانر مشترک با علاقه‌مندی‌های شما",
  shared_mood: "حال‌وهوای مشترک با علاقه‌مندی‌های شما",
};

const GENRE_LABELS: Record<string, string> = {
  action: "اکشن",
  adventure: "ماجراجویی",
  animation: "انیمیشن",
  comedy: "کمدی",
  crime: "جنایی",
  documentary: "مستند",
  drama: "درام",
  fantasy: "فانتزی",
  horror: "ترسناک",
  mystery: "معمایی",
  romance: "عاشقانه",
  science_fiction: "علمی‑تخیلی",
  thriller: "هیجانی",
  supernatural: "فراطبیعی",
  psychological: "روان‌شناختی",
  sports: "ورزشی",
  musical: "موزیکال",
  war: "جنگی",
  western: "وسترن",
};

export function reasonLabel(code: string): string | null {
  const [kind, key] = code.split(":");
  if (kind === "shared_genre" && key !== undefined) {
    const genre = GENRE_LABELS[key];
    const label = REASON_LABELS.shared_genre ?? null;
    return genre && label ? `${label}: ${genre}` : label;
  }
  if (kind === "shared_mood" && key !== undefined) {
    const mood = REASON_LABELS[key];
    const label = REASON_LABELS.shared_mood ?? null;
    return mood && label ? `${label}: ${mood}` : label;
  }
  if (kind === "genre" && key !== undefined) return GENRE_LABELS[key] ?? null;
  if (kind === "mood" && key !== undefined) return REASON_LABELS[key] ?? null;
  return REASON_LABELS[code] ?? null;
}

/**
 * Persian digits for display, Latin digits for storage and comparison.
 *
 * Numbers in the API are always Latin; only the rendered form becomes
 * Persian, so a copied value never round-trips through a locale.
 */
const PERSIAN_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];

export function toPersianDigits(value: string | number): string {
  return String(value).replace(/[0-9]/g, (digit) => PERSIAN_DIGITS[Number(digit)] ?? digit);
}

/** `۱۲+` style age-band label; the stored band stays `12+`. */
export function ageBandLabel(band: string): string {
  return `${toPersianDigits(band.replace("+", ""))}+`;
}

/** ۱۳۹۹-۰۱-۱۲ from an ISO instant, using the Iranian calendar. */
export function persianDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fa-IR-u-ca-persian", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
}
