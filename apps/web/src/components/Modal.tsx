import { useEffect, useId, useRef } from "react";

import { lockScroll, trapFocus } from "../lib/a11y";
import { COPY } from "../lib/persian";

interface ModalProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  describedBy?: string;
}

/**
 * The preview modal (§16.11).
 *
 * Contract, each piece traceable to a decision:
 *
 * - `role="dialog"` + `aria-modal`, labelled by its own heading;
 * - focus moves into the dialog and is trapped; closing returns focus to the
 *   control that opened it;
 * - `Esc` and the × button both close, and both are visible;
 * - background scroll is locked so the page behind cannot move under a
 *   screen-reader's virtual cursor;
 * - the × is labelled `بستن پیشنمایش`, not a bare glyph.
 */
export function Modal({ open, title, onClose, children, describedBy }: ModalProps): React.ReactElement | null {
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useEffect(() => {
    if (!open) return;
    const node = dialogRef.current;
    if (node === null) return;

    const releaseFocus = trapFocus(node);
    const releaseScroll = lockScroll();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      releaseScroll();
      releaseFocus();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 p-0 sm:items-center sm:p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={describedBy}
        tabIndex={-1}
        className="max-h-[90dvh] w-full max-w-2xl overflow-y-auto rounded-t-2xl bg-[var(--color-surface)] p-4 sm:rounded-2xl"
      >
        <div className="mb-3 flex items-start justify-between gap-4">
          <h2 id={titleId} className="text-xl font-bold">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label={COPY.closePreview}
            className="rounded-lg border border-[var(--color-border)] px-3 py-1 text-sm"
          >
            <span aria-hidden="true">×</span>
            <span className="sr-only">{COPY.closePreview}</span>
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
