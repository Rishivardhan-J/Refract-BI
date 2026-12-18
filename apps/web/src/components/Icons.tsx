/** Small inline-SVG status icons (no emoji, no text glyphs). Decorative: the words next to them carry the meaning. */
const base = "h-3.5 w-3.5 shrink-0 fill-none stroke-current stroke-2 [stroke-linecap:round] [stroke-linejoin:round]";
type P = { className?: string };
const svg = (d: React.ReactNode, c = "") => <svg viewBox="0 0 24 24" className={`${base} ${c}`} aria-hidden>{d}</svg>;

export const CheckIcon = ({ className }: P) => svg(<path d="M5 12.5l4.5 4.5L19 7.5" />, className);
export const AlertIcon = ({ className }: P) => svg(<><path d="M12 4l9 16H3z" /><path d="M12 10v4M12 17.5v.01" /></>, className);
export const CrossIcon = ({ className }: P) => svg(<path d="M6 6l12 12M18 6L6 18" />, className);
export const DashIcon = ({ className }: P) => svg(<path d="M6 12h12" />, className);
export const InfoIcon = ({ className }: P) => svg(<><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.5v.01" /></>, className);
export const SpinnerIcon = ({ className }: P) => svg(<path d="M12 3a9 9 0 1 0 9 9" />, `animate-spin ${className ?? ""}`);

export type CheckStatus = "pass" | "warn" | "fail" | "skip";
export function StatusIcon({ status }: { status: CheckStatus }) {
  if (status === "pass") return <CheckIcon />;
  if (status === "warn") return <AlertIcon />;
  if (status === "fail") return <CrossIcon />;
  return <DashIcon />;
}
