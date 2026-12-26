import { useCallback, useEffect, useState } from "react";

import type { Page, TitleCard as TitleCardModel } from "../../app/types";
import { InfiniteList } from "../../components/InfiniteList";
import { EmptyState, ErrorState, Spinner } from "../../components/States";
import { api, ApiFailure } from "../../lib/api";
import { COPY, toPersianDigits } from "../../lib/persian";
import { PreviewModal } from "./PreviewModal";
import { TitleCard } from "./TitleCard";

const TYPES = [
  { key: "", label: "همهٔ قالب‌ها" },
  { key: "film", label: "فیلم" },
  { key: "series", label: "سریال" },
  { key: "animation", label: "انیمیشن" },
];

const GENRES = [
  { key: "", label: "همهٔ ژانرها" },
  { key: "action", label: "اکشن" },
  { key: "adventure", label: "ماجراجویی" },
  { key: "comedy", label: "کمدی" },
  { key: "crime", label: "جنایی" },
  { key: "documentary", label: "مستند" },
  { key: "drama", label: "درام" },
  { key: "fantasy", label: "فانتزی" },
  { key: "horror", label: "ترسناک" },
  { key: "mystery", label: "معمایی" },
  { key: "romance", label: "عاشقانه" },
  { key: "science_fiction", label: "علمی‑تخیلی" },
  { key: "thriller", label: "هیجانی" },
  { key: "supernatural", label: "فراطبیعی" },
  { key: "psychological", label: "روان‌شناختی" },
  { key: "sports", label: "ورزشی" },
  { key: "musical", label: "موزیکال" },
  { key: "war", label: "جنگی" },
  { key: "western", label: "وسترن" },
];

const MOODS = [
  { key: "", label: "همهٔ حال‌وهواها" },
  { key: "tense", label: "پرتنش" },
  { key: "melancholic", label: "مالیخولیایی" },
  { key: "hopeful", label: "امیدوار" },
  { key: "warm", label: "گرم و صمیمی" },
  { key: "dark", label: "تاریک" },
  { key: "playful", label: "بازیگوش" },
  { key: "dreamlike", label: "رؤیاگون" },
  { key: "visceral", label: "تکان‌دهنده" },
];

const AGE_BANDS = ["0+", "6+", "12+", "16+", "18+"];

const SORTS = [
  { key: "title", label: "مرتب‌سازی: عنوان" },
  { key: "year_desc", label: "جدیدترین سال" },
  { key: "year_asc", label: "قدیمی‌ترین سال" },
];

function initialParam(name: string): string {
  if (typeof window === "undefined") return "";
  return new URLSearchParams(window.location.search).get(name) ?? "";
}

export function CatalogPage(): React.ReactElement {
  const [query, setQuery] = useState(() => initialParam("q"));
  const [type, setType] = useState(() => initialParam("content_type"));
  const [genre, setGenre] = useState(() => initialParam("genre"));
  const [mood, setMood] = useState(() => initialParam("mood"));
  const [ageMax, setAgeMax] = useState(() => initialParam("age_band_max"));
  const [sort, setSort] = useState(() => initialParam("sort") || "year_desc");
  const [items, setItems] = useState<TitleCardModel[]>([]);
  const [totalCount, setTotalCount] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<TitleCardModel | null>(null);

  const load = useCallback(
    async (pageNumber: number, reset: boolean) => {
      setLoading(true);
      setError(null);
      const params = new URLSearchParams({ page: String(pageNumber), page_size: "24" });
      if (query.trim()) params.set("q", query.trim());
      if (type) params.set("content_type", type);
      if (genre) params.set("genre", genre);
      if (mood) params.set("mood", mood);
      if (ageMax) params.set("age_band_max", ageMax);
      if (sort) params.set("sort", sort);

      try {
        const result = await api.get<Page<TitleCardModel>>(`/api/titles/?${params}`);
        setTotalCount(result.count);
        setItems((previous) => (reset ? result.results : [...previous, ...result.results]));
        setHasMore(result.next !== null);
        setPage(pageNumber);
      } catch (failure) {
        setError(failure instanceof ApiFailure && failure.detail ? failure.detail : COPY.commentsLoadFailed);
      } finally {
        setLoading(false);
      }
    },
    [query, type, genre, mood, ageMax, sort],
  );

  useEffect(() => {
    void load(1, true);
  }, [load]);

  const hasFilters = Boolean(query.trim() || type || genre || mood || ageMax);

  function clearFilters() {
    setQuery("");
    setType("");
    setGenre("");
    setMood("");
    setAgeMax("");
  }

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold">کاتالوگ کامل آثار</h1>
          <p className="text-sm text-[var(--color-ink-muted)]">
            مرور، جست‌وجو و فیلتر پیشرفته بر اساس قالب، ژانر، حال‌وهوا و ردهٔ سنی
          </p>
        </div>
        {totalCount === null ? null : (
          <span className="rounded-full bg-[var(--color-surface-subtle)] px-3.5 py-1 text-xs font-bold text-[var(--color-ink)]">
            {toPersianDigits(totalCount)} اثر در فهرست
          </span>
        )}
      </div>

      <section
        aria-label="فیلترهای کاتالوگ"
        className="grid gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 shadow-2xs"
      >
        <div className="flex flex-wrap gap-2">
          {TYPES.map((option) => (
            <button
              key={option.key || "all"}
              type="button"
              onClick={() => setType(option.key)}
              className={`min-h-10 rounded-xl border px-3.5 py-1.5 text-sm font-medium transition ${
                type === option.key
                  ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                  : "border-[var(--color-border)] bg-[var(--color-surface-subtle)] hover:border-[var(--color-ink)]"
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <label className="grid gap-1 sm:col-span-2 lg:col-span-2">
            <span className="text-xs font-bold text-[var(--color-ink-muted)]">جست‌وجو</span>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="نام فارسی یا انگلیسی فیلم، سریال یا انیمیشن…"
              className="min-h-11 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm"
            />
          </label>

          <label className="grid gap-1">
            <span className="text-xs font-bold text-[var(--color-ink-muted)]">ژانر</span>
            <select
              value={genre}
              onChange={(event) => setGenre(event.target.value)}
              className="min-h-11 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 text-sm"
            >
              {GENRES.map((g) => (
                <option key={g.key || "all"} value={g.key}>
                  {g.label}
                </option>
              ))}
            </select>
          </label>

          <label className="grid gap-1">
            <span className="text-xs font-bold text-[var(--color-ink-muted)]">حال‌وهوا</span>
            <select
              value={mood}
              onChange={(event) => setMood(event.target.value)}
              className="min-h-11 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 text-sm"
            >
              {MOODS.map((m) => (
                <option key={m.key || "all"} value={m.key}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>

          <label className="grid gap-1">
            <span className="text-xs font-bold text-[var(--color-ink-muted)]">مرتب‌سازی</span>
            <select
              value={sort}
              onChange={(event) => setSort(event.target.value)}
              className="min-h-11 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 text-sm"
            >
              {SORTS.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold text-[var(--color-ink-muted)]">حداکثر ردهٔ سنی:</span>
            <select
              aria-label="حداکثر رده‌سنی"
              value={ageMax}
              onChange={(event) => setAgeMax(event.target.value)}
              className="min-h-9 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-xs"
            >
              <option value="">همه</option>
              {AGE_BANDS.map((band) => (
                <option key={band} value={band}>
                  تا {toPersianDigits(band)}
                </option>
              ))}
            </select>
          </div>

          {hasFilters ? (
            <button
              type="button"
              onClick={clearFilters}
              className="rounded-lg border border-[var(--color-border)] px-3 py-1 text-xs font-medium hover:bg-[var(--color-surface-subtle)]"
            >
              پاک کردن فیلترها
            </button>
          ) : null}
        </div>
      </section>

      {error === null ? null : <ErrorState message={error} onRetry={() => void load(1, true)} />}
      {loading && items.length === 0 ? <Spinner /> : null}

      <InfiniteList
        label="فهرست آثار"
        listClassName="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4"
        items={items}
        hasMore={hasMore}
        loading={loading}
        onLoadMore={() => {
          if (!loading && hasMore) void load(page + 1, false);
        }}
        emptyState={<EmptyState message={COPY.notFound} />}
        endState={<span className="text-sm">به انتهای کاتالوگ رسیدید.</span>}
        renderItem={(item) => <TitleCard title={item} onSelect={setSelected} />}
      />

      <PreviewModal
        title={selected}
        surface="catalog"
        onClose={() => setSelected(null)}
        onSelectSimilar={(sim) => setSelected(sim)}
      />
    </div>
  );
}
