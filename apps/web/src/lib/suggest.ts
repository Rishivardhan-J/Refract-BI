import type { Dataset } from "./api";

/** Starter questions generated from the semantic layer (no LLM needed). */
export function suggestQuestions(ds: Dataset): string[] {
  const { metrics, dimensions, time_column } = ds.semantic;
  const m = metrics.find((x) => x.agg === "sum") ?? metrics[0];
  const cat = dimensions.find((d) => d.kind === "categorical");
  const out: string[] = [];
  if (m) out.push(`What is the ${m.label.toLowerCase()}?`);
  if (m && cat) out.push(`${m.label} by ${cat.label}`);
  if (m && time_column) out.push(`Monthly ${m.label.toLowerCase()}`);
  const second = dimensions.filter((d) => d.kind === "categorical")[1];
  const cnt = metrics.find((x) => x.name === "row_count");
  if (cnt && second) out.push(`How many rows by ${second.label}`);
  return out.slice(0, 4);
}
