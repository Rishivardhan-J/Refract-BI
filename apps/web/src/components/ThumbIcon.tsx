/** Thumbs up / down as crisp stroke icons that inherit the text colour; `filled` marks the chosen state.
 *  Decorative: the button or wrapper that holds it carries the accessible name. */
export function ThumbIcon({ dir, filled = false, className = "h-4 w-4" }: { dir: "up" | "down"; filled?: boolean; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" className={`${className} stroke-current stroke-[1.8] [stroke-linecap:round] [stroke-linejoin:round]`}
      fill={filled ? "currentColor" : "none"} style={dir === "down" ? { transform: "scaleY(-1)" } : undefined}>
      <path d="M7 10v11H4a1 1 0 0 1-1-1V11a1 1 0 0 1 1-1h3z" />
      <path d="M7 10l4-7a2.2 2.2 0 0 1 2.9 2.9L13 9h6.2a2 2 0 0 1 1.95 2.45l-1.6 7A2 2 0 0 1 17.6 20H7" />
    </svg>
  );
}
