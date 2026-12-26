import { useCallback, useRef } from "react";

import { classNames } from "../lib/format";

interface InfiniteListProps<T> {
  items: T[];
  renderItem: (item: T, index: number) => React.ReactNode;
  hasMore: boolean;
  loading: boolean;
  onLoadMore: () => void;
  emptyState: React.ReactNode;
  endState?: React.ReactNode;
  label: string;
  listClassName?: string;
}

/**
 * Infinite list with a real sentinel (§16.11).
 *
 * Why `IntersectionObserver` and not a scroll handler: a scroll handler
 * misfires while a screen reader scrolls the virtual cursor, and it cannot be
 * throttled without dropping the last event. The observer also gives the
 * component a single place to announce "more loaded" to assistive tech.
 *
 * The end marker is a `status`, not a dead div, so the approved end-of-list
 * sentence is read out instead of silently appearing.
 */
export function InfiniteList<T>({
  items,
  renderItem,
  hasMore,
  loading,
  onLoadMore,
  emptyState,
  endState,
  label,
  listClassName = "grid gap-3",
}: InfiniteListProps<T>): React.ReactElement {
  const sentinel = useRef<HTMLDivElement | null>(null);

  const observe = useCallback(
    (node: HTMLDivElement | null) => {
      sentinel.current = node;
      if (node === null) return;
      const observer = new IntersectionObserver(
        (entries) => {
          const [entry] = entries;
          if (entry?.isIntersecting === true && hasMore && !loading) {
            onLoadMore();
          }
        },
        { rootMargin: "400px 0px" },
      );
      observer.observe(node);
      return () => observer.disconnect();
    },
    [hasMore, loading, onLoadMore],
  );

  if (items.length === 0 && !loading) {
    return <>{emptyState}</>;
  }

  return (
    <section aria-label={label}>
      <ul className={listClassName}>
        {items.map((item, index) => (
          <li key={index}>{renderItem(item, index)}</li>
        ))}
      </ul>

      <div ref={observe} aria-hidden="true" className="h-1" />

      {loading ? (
        <p role="status" aria-live="polite" className="py-4 text-center text-[var(--color-ink-muted)]">
          در حال بارگذاری…
        </p>
      ) : null}

      {!hasMore && !loading ? (
        <div role="status" className={classNames("py-6 text-center", "text-[var(--color-ink-muted)]")}>
          {endState}
        </div>
      ) : null}
    </section>
  );
}
