import { AlertIcon, CheckIcon, CrossIcon } from "./Icons";

export type VStatus = "verified" | "caveat" | "unverified";

const LOOK = {
  verified: { label: "Verified", cls: "text-accent", icon: <CheckIcon /> },
  caveat: { label: "Caveat", cls: "text-warn", icon: <AlertIcon /> },
  unverified: { label: "Unverified", cls: "text-danger", icon: <CrossIcon /> },
} as const;

export const badgeClass = (s: VStatus) => LOOK[s].cls;

/** One badge for every place a result is checked (answer cards, Why?, dashboard tiles). The reason is the tooltip. */
export function VerificationBadge({ status, reason }: { status: VStatus; reason?: string }) {
  const l = LOOK[status];
  return (
    <span className={`inline-flex items-center gap-1 text-xs font-medium ${l.cls}`} title={reason}>{l.icon}{l.label}</span>
  );
}
