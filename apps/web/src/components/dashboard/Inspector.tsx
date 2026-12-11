import { useState } from "react";
import type { Dataset } from "../../lib/api";
import { draftOf, GRAINS, inspectorOps, MARK_LABEL, MARKS, type InspectorDraft, type Kinds } from "../../lib/dash";
import type { SpecPatch, TileSpec } from "../../lib/spec";

interface Props {
  tile: TileSpec;
  semantic: Dataset["semantic"];
  kinds: Kinds;
  busy: boolean;
  error: string | null;
  onApply: (ops: SpecPatch[]) => void;
  onClose: () => void;
  onRemove: () => void;
}

/** Click inspector: edits become the same typed patches the chat box makes, so both land in one undo history. */
export function Inspector({ tile, semantic, kinds, busy, error, onApply, onClose, onRemove }: Props) {
  const [d, setD] = useState<InspectorDraft>(() => draftOf(tile));
  const ops = inspectorOps(tile, d, kinds);
  const dated = d.dimensions.some((n) => kinds[n] === "temporal");
  const toggle = (list: string[], v: string, max: number) =>
    list.includes(v) ? list.filter((x) => x !== v) : [...list, v].slice(-max);
  return (
    <aside aria-label="Chart settings" className="space-y-3 rounded-xl border border-border bg-surface p-3 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">Chart settings</h3>
        <button onClick={onClose} aria-label="Close settings" className="text-muted hover:text-fg">✕</button>
      </div>
      <label className="block">
        <span className="text-xs text-muted">Title</span>
        <input value={d.title} maxLength={120} onChange={(e) => setD({ ...d, title: e.target.value })}
          className="mt-0.5 w-full rounded border border-border bg-bg px-2 py-1" />
      </label>
      <label className="block">
        <span className="text-xs text-muted">Chart type</span>
        <select value={d.mark} onChange={(e) => setD({ ...d, mark: e.target.value })}
          className="mt-0.5 w-full rounded border border-border bg-bg px-2 py-1">
          {MARKS.map((m) => <option key={m} value={m}>{MARK_LABEL[m]}</option>)}
        </select>
      </label>
      <fieldset>
        <legend className="text-xs text-muted">Measures (up to 3)</legend>
        <div className="mt-0.5 max-h-32 space-y-0.5 overflow-auto">
          {semantic.metrics.map((m) => (
            <label key={m.name} className="flex items-center gap-2">
              <input type="checkbox" checked={d.metrics.includes(m.name)} onChange={() => setD({ ...d, metrics: toggle(d.metrics, m.name, 3) })} /> {m.label}
            </label>))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="text-xs text-muted">Group by (up to 2)</legend>
        <div className="mt-0.5 max-h-32 space-y-0.5 overflow-auto">
          {semantic.dimensions.map((x) => (
            <label key={x.name} className="flex items-center gap-2">
              <input type="checkbox" checked={d.dimensions.includes(x.name)} onChange={() => setD({ ...d, dimensions: toggle(d.dimensions, x.name, 2) })} /> {x.label}
            </label>))}
        </div>
      </fieldset>
      {dated && (
        <label className="block">
          <span className="text-xs text-muted">Date grouping</span>
          <select value={d.time_grain ?? "month"} onChange={(e) => setD({ ...d, time_grain: e.target.value })}
            className="mt-0.5 w-full rounded border border-border bg-bg px-2 py-1">
            {GRAINS.map((g) => <option key={g} value={g}>{g}</option>)}
          </select>
        </label>)}
      {tile.query.filters.length > 0 && (
        <p className="text-xs text-muted">This chart also has {tile.query.filters.length} filter{tile.query.filters.length > 1 ? "s" : ""} of its own:{" "}
          {tile.query.filters.map((f) => `${f.field} ${f.op} ${Array.isArray(f.value) ? f.value.join("–") : String(f.value)}`).join("; ")}</p>)}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
      <div className="flex items-center justify-between gap-2">
        <button onClick={() => onApply(ops)} disabled={busy || ops.length === 0 || d.metrics.length === 0}
          className="rounded-md bg-accent px-3 py-1.5 font-medium text-accent-fg disabled:opacity-50">{busy ? "Applying…" : "Apply"}</button>
        <button onClick={onRemove} className="text-xs text-danger underline">Remove chart</button>
      </div>
    </aside>
  );
}
