import { useQuery } from "@tanstack/react-query";
import type { FieldValues, FilterValues } from "../../lib/api";
import { dirtyFilters, isEmptyValue, type Kinds } from "../../lib/dash";
import type { DashboardSpec, FilterSpec } from "../../lib/spec";
import { Popover } from "../Popover";

interface Props {
  spec: DashboardSpec;
  kinds: Kinds;
  labels?: Record<string, string>;
  values: FilterValues;
  onValues: (v: FilterValues) => void;
  scope: string; // cache scope (dashboard id or share token)
  version: number; // data version, part of the cache key
  fetchValues: (field: string) => Promise<FieldValues>;
  editable?: boolean;
  onAdd?: (field: string) => void;
  onRemove?: (id: string) => void;
  onSaveDefaults?: (filters: FilterSpec[]) => void;
}

export function FilterBar(p: Props) {
  const free = Object.keys(p.kinds).filter((f) => !p.spec.filters.some((x) => x.field === f));
  const dirty = p.editable ? dirtyFilters(p.spec, p.values) : [];
  const anyActive = p.spec.filters.some((f) => !isEmptyValue(p.values[f.id]));
  if (!p.spec.filters.length && !p.editable) return null;
  return (
    <section aria-label="Filters" className="flex flex-wrap items-center gap-2">
      {p.spec.filters.map((f) => (
        <span key={f.id} className="inline-flex items-center gap-1">
          <Control f={f} p={p} />
          {p.editable && p.onRemove && (
            <button onClick={() => p.onRemove!(f.id)} aria-label={`Remove filter ${f.label ?? f.field}`} className="text-xs text-muted hover:text-danger">✕</button>)}
        </span>
      ))}
      {p.editable && p.onAdd && free.length > 0 && (
        <select aria-label="Add filter" value="" onChange={(e) => e.target.value && p.onAdd!(e.target.value)}
          className="rounded-md border border-dashed border-border bg-bg px-2 py-1 text-sm text-muted">
          <option value="">+ Add filter</option>
          {free.map((f) => <option key={f} value={f}>{p.labels?.[f] ?? f.replace(/_/g, " ")}</option>)}
        </select>)}
      {anyActive && <button onClick={() => p.onValues(Object.fromEntries(p.spec.filters.map((f) => [f.id, null])))} className="text-xs underline text-muted">Clear all</button>}
      {dirty.length > 0 && p.onSaveDefaults && (
        <button onClick={() => p.onSaveDefaults!(dirty)} className="text-xs underline text-muted" title="Make the current filter values the starting point whenever this dashboard opens">
          Save as default</button>)}
    </section>
  );
}

function useFieldValues(p: Props, field: string, enabled: boolean) {
  return useQuery({ queryKey: ["field-values", p.scope, field, p.version], queryFn: () => p.fetchValues(field), enabled, staleTime: 60_000 });
}

function Control({ f, p }: { f: FilterSpec; p: Props }) {
  const label = f.label ?? f.field.replace(/_/g, " ");
  const cur = p.values[f.id];
  const set = (v: unknown) => p.onValues({ ...p.values, [f.id]: v });
  const q = useFieldValues(p, f.field, true);
  const data = q.data;

  if (f.type === "daterange") {
    const [lo, hi] = Array.isArray(cur) ? (cur as (string | null)[]) : [null, null];
    const range = data && data.kind === "temporal" ? data : null;
    const upd = (a: string | null, b: string | null) => set(!a && !b ? null : [a || null, b || null]);
    return (
      <fieldset className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-sm">
        <legend className="sr-only">{label}</legend>
        <span className="text-muted">{label}</span>
        <input type="date" aria-label={`${label} from`} value={lo ?? ""} min={range?.min ?? undefined} max={hi ?? range?.max ?? undefined}
          onChange={(e) => upd(e.target.value, hi ?? null)} className="rounded bg-bg px-1 py-0.5" />
        <span aria-hidden className="text-muted">–</span>
        <input type="date" aria-label={`${label} to`} value={hi ?? ""} min={lo ?? range?.min ?? undefined} max={range?.max ?? undefined}
          onChange={(e) => upd(lo ?? null, e.target.value)} className="rounded bg-bg px-1 py-0.5" />
      </fieldset>
    );
  }
  const options = data && "values" in data ? data.values : [];
  if (f.type === "select") {
    return (
      <label className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-sm">
        <span className="text-muted">{label}</span>
        <select value={typeof cur === "string" ? cur : ""} onChange={(e) => set(e.target.value || null)} className="rounded bg-bg px-1 py-0.5">
          <option value="">All</option>
          {options.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      </label>
    );
  }
  const picked = new Set(Array.isArray(cur) ? (cur as string[]) : cur ? [String(cur)] : []);
  const toggle = (o: string) => { const n = new Set(picked); if (n.has(o)) n.delete(o); else n.add(o); set(n.size ? [...n] : null); };
  const summary = picked.size === 0 ? "All" : picked.size <= 2 ? [...picked].join(", ") : `${picked.size} selected`;
  return (
    <Popover label={<><span className="text-muted">{label}:</span> <span className={picked.size ? "font-medium" : ""}>{summary}</span></>}>
      {q.isPending ? <p className="px-1 text-xs text-muted">Loading…</p> : (
        <ul className="max-h-60 space-y-0.5 overflow-auto" aria-label={`${label} values`}>
          {options.map((o) => (
            <li key={o}><label className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 text-sm hover:bg-surface-2">
              <input type="checkbox" checked={picked.has(o)} onChange={() => toggle(o)} /> {o}</label></li>
          ))}
          {data && "truncated" in data && data.truncated && <li className="px-1 text-xs text-muted">Showing the first 200 values.</li>}
        </ul>)}
    </Popover>
  );
}
