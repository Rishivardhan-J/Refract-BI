import { useEffect, useRef, useState, type ReactNode } from "react";

/** A button that opens a floating panel; closes on outside click and Escape. */
export function Popover({ label, children, className = "", align = "left", title, bare = false, ariaLabel }: {
  label: ReactNode; children: ReactNode | ((close: () => void) => ReactNode); className?: string; align?: "left" | "right"; title?: string;
  bare?: boolean; ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <span ref={root} className="relative inline-block">
      <button type="button" aria-haspopup="true" aria-expanded={open} title={title} aria-label={ariaLabel} onClick={() => setOpen((v) => !v)}
        className={`${bare ? "" : "rounded-md border border-border px-2.5 py-1 text-sm hover:bg-surface-2"} ${className}`}>{label}</button>
      {open && (
        <div className={`absolute z-30 mt-1 min-w-48 max-w-72 rounded-lg border border-border bg-surface p-2 shadow-lg ${align === "right" ? "right-0" : "left-0"}`}>
          {typeof children === "function" ? children(() => setOpen(false)) : children}
        </div>
      )}
    </span>
  );
}
