import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure } from "../../lib/api";
import { COPY } from "../../lib/persian";
import { EmptyState, ErrorState, Spinner } from "../../components/States";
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
    <div className="grid gap-4 py-6">
      <h1 className="text-2xl font-bold">کاتالوگ</h1>

      <form
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          void load(1, true);
        }}
        className="flex flex-wrap items-end gap-3"
      >
        <label className="grid gap-1">
          <span>جست‌وجو</span>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
        </label>

        <fieldset className="flex flex-wrap gap-2">
          <legend className="mb-1 w-full">نوع</legend>
          {FILTERS.map((filter) => (
            <label key={filter.value} className="inline-flex items-center gap-1">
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
        </fieldset>
      </form>

      {error === null ? null : <ErrorState message={error} onRetry={() => void load(1, true)} />}

      {loading && items.length === 0 ? <Spinner /> : null}

      {items.length === 0 && !loading && error === null ? (
        <EmptyState message={COPY.notFound} />
      ) : null}

      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {items.map((item) => (
          <li key={item.id}>
            <TitleCard title={item} onOpen={setPreview} />
          </li>
        ))}
      </ul>

      {hasMore && !loading ? (
        <button
          type="button"
          onClick={() => void load(page + 1, false)}
          className="mx-auto min-h-11 rounded-lg border border-[var(--color-border)] px-6 py-2"
        >
          نمایش بیشتر
        </button>
      ) : null}

      <PreviewModal title={preview} onClose={() => setPreview(null)} />
    </div>
  );
}
