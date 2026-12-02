/**
 * Accessibility utilities for the two controls that are easy to get wrong:
 * the modal (focus trap + return focus) and the infinite list (announcements).
 *
 * Ten criteria are pinned in §16.11; these helpers implement the ones that
 * cannot be expressed in CSS alone. Contrast is expressed in `styles.css`.
 */

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

export function focusableWithin(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => !element.hasAttribute("hidden") && element.offsetParent !== null,
  );
}

/**
 * Trap focus inside `container`; returns the cleanup that restores focus.
 *
 * The listener is on `keydown` so it sees Tab before the browser moves focus,
 * and it wraps explicitly: without the wrap, a `Tab` from the last control
 * escapes into the page behind the dialog, which is the classic modal bug.
 */
export function trapFocus(container: HTMLElement): () => void {
  const previous = document.activeElement as HTMLElement | null;

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== "Tab") return;
    const items = focusableWithin(container);
    if (items.length === 0) {
      event.preventDefault();
      return;
    }
    const first = items[0] as HTMLElement;
    const last = items[items.length - 1] as HTMLElement;
    const active = document.activeElement;

    if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    } else if (event.shiftKey && active === first) {
      event.preventDefault();
      last.focus();
    }
  };

  container.addEventListener("keydown", onKeyDown);
  const items = focusableWithin(container);
  (items[0] ?? container).focus();

  return () => {
    container.removeEventListener("keydown", onKeyDown);
    previous?.focus();
  };
}

/** Lock body scroll while a dialog owns the screen. */
export function lockScroll(): () => void {
  const { overflow } = document.body.style;
  document.body.style.overflow = "hidden";
  return () => {
    document.body.style.overflow = overflow;
  };
}
