import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure } from "../../lib/api";
import { COPY } from "../../lib/persian";
import { ErrorState, Spinner } from "../../components/States";
import { PreviewModal } from "./PreviewModal";
import { TitleCard } from "./TitleCard";
import type { Page, TitleCard as TitleCardData } from "../../app/types";

const PAGE_SIZE = 20;

const FILTERS = [
  { value: "", label: "همه" },
  { value: "film", label: "فیلم" },
  { value: "series", label: "سریال" },
  { value: "animation", label: "انیمیشن" },
] as const;

/**
 * Catalogue with server-side filters (§16.10).
 *
 * Every filter change resets to page 1. The "load more" button is explicit
 * rather than infinite scroll: this is a browsing surface, and a user who
 * reached card 40 on purpose should not lose that place to a stray wheel tick.
 */
export function CatalogPage(): React.ReactElement {
  const [items, setItems] = useState<TitleCardData[]>([]);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [contentType, setContentType] = useState("");
  const [query, setQuery] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<TitleCardData | null>(null);

  const load = useCallback(
    async (targetPage: number, replace: boolean) => {
      setLoading(true);
      setError(null);
      const params = new URLSearchParams({ page: String(targetPage), page_size: String(PAGE_SIZE) });
      if (contentType !== "") params.set("content_type", contentType);
      if (query.trim() !== "") params.set("q", query.trim());

      try {
        const body = await api.get<Page<TitleCardData>>(`/api/titles/?${params.toString()}`);
        setCount(body.count);
        setItems((previous) => (replace ? body.results : [...previous, ...body.results]));
        setPage(targetPage);
      } catch (failure) {
        setError(failure instanceof ApiFailure ? failure.detail ?? COPY.notFound : COPY.notFound);
      } finally {
        setLoading(false);
      }
    },
    [contentType, query],
  );

  useEffect(() => {
    void load(1, true);
  }, [load]);

  const hasMore = items.length < count;

  return (
    <div className="catalog-page">
      <section className="catalog-hero" aria-labelledby="catalog-title">
        <div className="catalog-hero__copy">
          <p className="eyebrow"><span aria-hidden="true">✳</span> تماشای بعدی‌ات را پیدا کن</p>
          <h1 id="catalog-title">یه قصهٔ خوب،<br /><em>همیشه یه جایی هست.</em></h1>
          <p className="catalog-hero__intro">
            از بین فیلم‌ها، سریال‌ها و انیمیشن‌ها بگرد؛ شاید انتخاب امشب همین‌جا باشد.
          </p>
          <a className="hero-link" href="#catalog-browse">گشتن در کاتالوگ <span aria-hidden="true">←</span></a>
        </div>
        <div className="hero-art" aria-hidden="true">
          <span className="hero-art__sun" />
          <span className="hero-art__arch hero-art__arch--back" />
          <span className="hero-art__arch hero-art__arch--front" />
          <span className="hero-art__spark hero-art__spark--one">✦</span>
          <span className="hero-art__spark hero-art__spark--two">✳</span>
          <span className="hero-art__caption">هر شب، یک انتخاب تازه</span>
        </div>
      </section>

      <section id="catalog-browse" className="browse-section" aria-labelledby="browse-title">
        <div className="section-heading">
          <div>
            <p className="eyebrow">کتابخانهٔ تماشا</p>
            <h2 id="browse-title">چی ببینیم؟</h2>
          </div>
          <p className="result-count" aria-live="polite">
            {loading ? "در حال بارگذاری…" : `${count.toLocaleString("fa-IR")} عنوان`}
          </p>
        </div>

        <form
          role="search"
          className="catalog-tools"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery(searchTerm.trim());
          }}
        >
          <label className="search-field">
            <span className="sr-only">جست‌وجوی عنوان</span>
            <span className="search-field__icon" aria-hidden="true">⌕</span>
            <input
              type="search"
              value={searchTerm}
              onChange={(event) => setSearchTerm(event.target.value)}
              placeholder="اسم فیلم یا حال‌وهوای دلخواهت…"
              className="search-field__input"
            />
            <button type="submit" className="button button--primary">جست‌وجو</button>
          </label>

          <fieldset className="filter-group">
            <legend>نمایش بر اساس</legend>
            <div className="filter-chips">
              {FILTERS.map((filter) => (
                <label key={filter.value} className={`filter-chip ${contentType === filter.value ? "is-selected" : ""}`}>
                  <input
                    type="radio"
                    name="content_type"
                    value={filter.value}
                    checked={contentType === filter.value}
                    onChange={() => setContentType(filter.value)}
                  />
                  <span>{filter.label}</span>
                </label>
              ))}
            </div>
          </fieldset>
        </form>

        {error === null ? null : <ErrorState message={error} onRetry={() => void load(1, true)} />}
        {loading && items.length === 0 ? <Spinner /> : null}

        {items.length === 0 && !loading && error === null ? (
          <div className="empty-catalog">
            <span className="empty-catalog__icon" aria-hidden="true">✧</span>
            <h3>{COPY.notFound}</h3>
            <p>هنوز عنوانی برای نمایش در کاتالوگ نیست. بعد از بارگذاری داده‌ها، فیلم‌ها و سریال‌ها اینجا ظاهر می‌شوند.</p>
          </div>
        ) : null}

        <ul className="title-grid">
          {items.map((item) => (
            <li key={item.id}>
              <TitleCard title={item} onOpen={setPreview} />
            </li>
          ))}
        </ul>

        {hasMore && !loading ? (
          <button type="button" onClick={() => void load(page + 1, false)} className="button button--load-more">
            نمایش عنوان‌های بیشتر
          </button>
        ) : null}
      </section>

      <PreviewModal title={preview} onClose={() => setPreview(null)} />
    </div>
  );
}
