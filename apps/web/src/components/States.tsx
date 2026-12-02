import { COPY } from "../lib/persian";

/** Shared empty/error/loading states, so no screen invents its own copy. */

export function Spinner({ label = "در حال بارگذاری" }: { label?: string }): React.ReactElement {
  return (
    <div role="status" aria-live="polite" className="flex items-center gap-2 py-6 text-[var(--color-ink-muted)]">
      <span
        aria-hidden="true"
        className="inline-block size-5 animate-spin rounded-full border-2 border-current border-t-transparent"
      />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({ message }: { message: string }): React.ReactElement {
  return (
    <p role="status" className="py-8 text-center text-[var(--color-ink-muted)]">
      {message}
    </p>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}): React.ReactElement {
  return (
    <div role="alert" className="flex flex-col items-center gap-3 py-8 text-center">
      <p className="text-[var(--color-danger)]">{message}</p>
      {onRetry === undefined ? null : (
        <button
          type="button"
          onClick={onRetry}
          className="min-h-11 rounded-lg border border-[var(--color-border)] px-4 py-2"
        >
          {COPY.retry}
        </button>
      )}
    </div>
  );
}
