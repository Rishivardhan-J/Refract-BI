import type { SampleInfo } from "./api";

/** What the first screen shows if the API can't list samples (kept in step with the server's SAMPLE_INFO). */
export const FALLBACK_SAMPLES: SampleInfo[] = [
  { name: "retail", title: "Retail orders", description: "Two years of orders across regions, channels and customer segments.", best_for: "Ask “Why did total amount drop?”: a planted story is waiting." },
  { name: "sales", title: "Sales", description: "Simple order lines by region and product.", best_for: "Your first questions, charts and a dashboard." },
  { name: "logistics", title: "Logistics", description: "Shipments with carriers, delays, weight and cost.", best_for: "Averages, delays by carrier, and an ambiguous question to see Refract ask back." },
  { name: "messy_sales", title: "Messy sales export", description: "A real-world style export: text dates and amounts, inconsistent spellings, duplicates and gaps.", best_for: "The Clean tab: review fixes, then ask." },
  { name: "subscriptions", title: "SaaS subscriptions", description: "Customer accounts with plans, MRR and status, including names, emails and phone numbers.", best_for: "See how personal data is flagged and kept from the AI." },
];

const KEY = "refract-guide-dismissed";
export function guideDismissed(): boolean {
  try { return localStorage.getItem(KEY) === "1"; } catch { return false; }
}
export function dismissGuide(): void {
  try { localStorage.setItem(KEY, "1"); } catch { /* private window: it just comes back next visit */ }
}
