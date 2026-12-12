import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { focusables } from "../lib/a11y";

/** A button that opens a floating panel; closes on outside click and Escape. */
export function Popover({ label, children, className = "", align = "left", title, bare = false, ariaLabel }: {
  label: ReactNode; children: ReactNode | ((close: () => void) => ReactNode); className?: string; align?: "left" | "right"; title?: string;
  bare?: boolean; ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); trigger.current?.focus(); } };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    focusables(panel.current)[0]?.focus(); // keyboard users land on the first action
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <span ref={root} className="relative inline-block">
      <button ref={trigger} type="button" aria-expanded={open} aria-controls={open ? id : undefined} title={title} aria-label={ariaLabel} onClick={() => setOpen((v) => !v)}
        className={`${bare ? "" : "rounded-md border border-border px-2.5 py-1 text-sm hover:bg-surface-2"} ${className}`}>{label}</button>
      {open && (
        <div ref={panel} id={id} role="group" aria-label={ariaLabel ?? title} className={`absolute z-30 mt-1 min-w-48 max-w-72 rounded-lg border border-border bg-surface p-2 shadow-lg ${align === "right" ? "right-0" : "left-0"}`}>
          {typeof children === "function" ? children(() => { setOpen(false); trigger.current?.focus(); }) : children}
        </div>
      )}
    </span>
  );
}
