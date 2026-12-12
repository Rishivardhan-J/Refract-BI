import { useEffect, type RefObject } from "react";

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

export function focusables(root: HTMLElement | null): HTMLElement[] {
  return root ? Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => { const st = getComputedStyle(el); return !el.hidden && st.display !== "none" && st.visibility !== "hidden"; }) : [];
}

/** Modal behaviour: move focus into the dialog, keep Tab inside it, close on Escape, and give focus back on close. */
export function useDialogFocus(ref: RefObject<HTMLElement | null>, onClose: () => void) {
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); onClose(); return; }
      if (e.key !== "Tab" || !ref.current) return;
      const items = focusables(ref.current);
      if (items.length === 0) { e.preventDefault(); ref.current.focus(); return; }
      const first = items[0], last = items[items.length - 1], active = document.activeElement;
      if (e.shiftKey && (active === first || active === ref.current)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); opener?.focus?.(); };
  }, [ref, onClose]);
}

/** Roving-tabindex keys for a horizontal tablist: arrows move between tabs, Home/End jump. */
export function tabKeys(e: React.KeyboardEvent, count: number, index: number, select: (i: number) => void) {
  const next = e.key === "ArrowRight" ? (index + 1) % count : e.key === "ArrowLeft" ? (index - 1 + count) % count
    : e.key === "Home" ? 0 : e.key === "End" ? count - 1 : null;
  if (next === null) return;
  e.preventDefault();
  select(next);
  requestAnimationFrame(() => document.getElementById(`tab-${next}`)?.focus());
}
