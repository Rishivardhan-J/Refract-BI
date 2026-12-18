import type { Answer, Dataset } from "./api";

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

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Next questions to try after an answer, from the query it ran (no LLM). Phrased so keyword mode answers them too. */
export function followUps(a: Pick<Answer, "ir" | "custom_sql">, ds: Dataset, max = 3): string[] {
  const ir = a.ir;
  if (!ir || a.custom_sql) return [];
  const sem = ds.semantic;
  const m = sem.metrics.find((x) => x.name === ir.metrics[0]);
  if (!m) return [];
  const label = cap(m.label), kind = (n: string) => sem.dimensions.find((d) => d.name === n)?.kind;
  const hasTime = ir.dimensions.some((d) => kind(d) === "temporal");
  const cats = ir.dimensions.filter((d) => kind(d) !== "temporal");
  const out: string[] = [];
  if (!hasTime && sem.time_column) out.push(`${label} by month`);
  const next = sem.dimensions.find((d) => d.kind !== "temporal" && !ir.dimensions.includes(d.name));
  if (next) out.push(`${label} by ${next.label}`);
  const only = sem.dimensions.find((d) => d.name === cats[0]);
  if (only && cats.length === 1 && !hasTime && ir.limit > 5) out.push(`Top 5 ${only.label} by ${m.label.toLowerCase()}`);
  const other = sem.metrics.find((x) => x.agg === "avg" && x.name !== m.name);
  if (other && ir.dimensions.length > 0 && !hasTime) out.push(`${cap(other.label)} by ${sem.dimensions.find((d) => d.name === ir.dimensions[0])?.label ?? ir.dimensions[0]}`);
  return [...new Set(out)].filter(Boolean).slice(0, max);
}

/** Things to try in a dashboard's edit box, phrased from this dataset's own columns (so they work on every sample). */
export function editIdeas(ds: Dataset): { ideas: string[]; add: string } {
  const sem = ds.semantic;
  const m = sem.metrics.find((x) => x.agg === "sum") ?? sem.metrics.find((x) => x.name !== "row_count") ?? sem.metrics[0];
  const cat = sem.dimensions.find((d) => d.kind === "categorical" && !d.private);
  const time = ds.profile.columns.find((c) => c.name === sem.time_column);
  const year = /^(\d{4})/.exec(String(time?.max ?? ""))?.[1];
  const add = m && cat ? `${m.label.toLowerCase()} by ${cat.label.toLowerCase()}` : m ? m.label.toLowerCase() : "number of rows";
  const ideas = ["make chart 1 a line", ...(year ? [`only ${year}`] : []), `add ${add}`, "rename the dashboard to Weekly review"];
  return { ideas, add };
}
