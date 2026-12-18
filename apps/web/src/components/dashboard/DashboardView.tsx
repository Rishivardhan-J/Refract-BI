import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  createDashboard, deleteDashboard, fieldValues, getDashboard, listDashboards, queryDashboard, redoDashboard, undoDashboard,
  type CrossFilter, type Dashboard, type Dataset, type FilterValues,
} from "../../lib/api";
import {
  activeValues, contentKey, csvOf, describeOps, downloadText, fileSafe, layoutPatch, syncValues, toggleCross, type GridItem, type Kinds,
} from "../../lib/dash";
import type { FilterSpec, SpecPatch } from "../../lib/spec";
import { useApp } from "../../lib/store";
import { usePatch } from "../../lib/useDash";
import { ChangesBanner } from "./ChangesBanner";
import { Canvas } from "./Canvas";
import { EditBox } from "./EditBox";
import { FilterBar } from "./FilterBar";
import { Inspector } from "./Inspector";
import { ShareDialog } from "./ShareDialog";
import { WhyDialog } from "./WhyDialog";
import { editIdeas } from "../../lib/suggest";
import { friendly } from "../../lib/errors";

export function DashboardView({ ds }: { ds: Dataset }) {
  const qc = useQueryClient();
  const dashId = useApp((s) => s.dashId);
  const setDashId = useApp((s) => s.setDashId);
  const setTab = useApp((s) => s.setTab);
  const [newName, setNewName] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [panel, setPanel] = useState<"share" | null>(null);
  const [whyTile, setWhyTile] = useState<string | null>(null);
  const [cross, setCross] = useState<CrossFilter | null>(null);
  const [values, setValues] = useState<FilterValues>({});
  const patch = usePatch();

  const list = useQuery({ queryKey: ["dashboards", ds.id], queryFn: () => listDashboards(ds.id) });
  useEffect(() => { if (!dashId && list.data?.length) setDashId(list.data[0].id); }, [dashId, list.data, setDashId]);
  const dq = useQuery({ queryKey: ["dashboard", dashId], queryFn: () => getDashboard(dashId!), enabled: !!dashId, retry: false });
  useEffect(() => { if (dq.isError) setDashId(null); }, [dq.isError, setDashId]);
  const dash = dq.data;

  const kinds: Kinds = useMemo(() => Object.fromEntries(ds.semantic.dimensions.map((d) => [d.name, d.kind])), [ds.semantic]);
  const labels = useMemo(() => Object.fromEntries(ds.semantic.dimensions.map((d) => [d.name, d.label])), [ds.semantic]);

  // new dashboard: start from its saved filter defaults; edits: keep what the user set, default what is new
  useEffect(() => { setCross(null); setSelected(null); setPanel(null); setWhyTile(null); setValues({}); }, [dashId]);
  useEffect(() => { if (dash) setValues((cur) => syncValues(dash.spec, cur)); }, [dash?.id, dash?.spec.filters.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const body = dash ? activeValues(dash.spec, values) : {};
  const res = useQuery({
    queryKey: ["dash-results", dash?.id, dash && contentKey(dash.spec), ds.version, JSON.stringify(body), JSON.stringify(cross)],
    queryFn: () => queryDashboard(dash!.id, body, cross ? [cross] : []),
    enabled: !!dash, placeholderData: keepPreviousData,
  });

  const apply = (ops: SpecPatch[], description = describeOps(ops)) =>
    patch.mutateAsync({ id: dash!.id, ops, description });
  const setDash = (d: Dashboard) => { qc.setQueryData(["dashboard", d.id], d); void qc.invalidateQueries({ queryKey: ["dashboards"] }); };

  const create = useMutation({
    mutationFn: (title: string) => createDashboard(ds.id, title),
    onSuccess: (d) => { setNewName(""); qc.setQueryData(["dashboard", d.id], d); void qc.invalidateQueries({ queryKey: ["dashboards"] }); setDashId(d.id); },
  });
  const step = useMutation({ mutationFn: (dir: "undo" | "redo") => (dir === "undo" ? undoDashboard : redoDashboard)(dash!.id), onSuccess: setDash });
  const remove = useMutation({
    mutationFn: () => deleteDashboard(dash!.id),
    onSuccess: () => { setDashId(null); void qc.invalidateQueries({ queryKey: ["dashboards"] }); },
  });

  const onLayout = (grid: GridItem[]) => { const op = layoutPatch(dash!.spec, grid); if (op) void apply([op], "Moved charts").catch(() => undefined); };
  const onCross = (tile: string, field: string, value: string | number | boolean) => setCross((c) => toggleCross(c, tile, field, value));
  const addFilter = (field: string) => {
    const temporal = kinds[field] === "temporal";
    const used = new Set(dash!.spec.filters.map((f) => f.id));
    let id = `f_${field}`.slice(0, 60); for (let n = 2; used.has(id); n++) id = `f_${field}_${n}`.slice(0, 64);
    void apply([{ op: "add_filter", filter: { id, field, type: temporal ? "daterange" : "multiselect", label: labels[field] } }], `Added filter on ${labels[field] ?? field}`).catch(() => undefined);
  };
  const saveDefaults = (fs: FilterSpec[]) =>
    void apply(fs.map((f) => ({ op: "set_filter_default" as const, id: f.id, value: (activeValues(dash!.spec, values)[f.id] ?? null) as never })), "Saved filter defaults").catch(() => undefined);

  const results = res.data?.tiles;
  const exportAll = () => results?.forEach((t) => { if (t.columns && t.rows?.length) downloadText(`${fileSafe(t.chart.title ?? t.id)}.csv`, csvOf(t.columns, t.rows)); });
  const tile = dash?.spec.tiles.find((t) => t.id === selected);

  return (
    <section aria-label="Dashboards" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {list.data && list.data.length > 0 && (
          <select aria-label="Dashboard" value={dashId ?? ""} onChange={(e) => setDashId(e.target.value)}
            className="rounded-md border border-border bg-surface px-2 py-1.5 text-sm">
            {list.data.map((d) => <option key={d.id} value={d.id}>{d.title} ({d.tiles})</option>)}
          </select>)}
        <form onSubmit={(e) => { e.preventDefault(); create.mutate(newName.trim() || "Untitled dashboard"); }} className="flex gap-1">
          <input value={newName} onChange={(e) => setNewName(e.target.value)} maxLength={120} aria-label="New dashboard name" placeholder="New dashboard…"
            className="w-44 rounded-md border border-border bg-surface px-2 py-1.5 text-sm" />
          <button disabled={create.isPending} className="rounded-md border border-border px-2.5 py-1.5 text-sm hover:bg-surface-2 disabled:opacity-50">Create</button>
        </form>
        {dash && (
          <div className="ml-auto flex flex-wrap items-center gap-2 text-sm">
            <button onClick={() => step.mutate("undo")} disabled={!dash.can_undo || step.isPending} className="rounded-md border border-border px-2.5 py-1 hover:bg-surface-2 disabled:opacity-40">Undo</button>
            <button onClick={() => step.mutate("redo")} disabled={!dash.can_redo || step.isPending} className="rounded-md border border-border px-2.5 py-1 hover:bg-surface-2 disabled:opacity-40">Redo</button>
            <button onClick={exportAll} disabled={!results?.length} className="rounded-md border border-border px-2.5 py-1 hover:bg-surface-2 disabled:opacity-40">Export CSVs</button>
            <button onClick={() => setPanel(panel === "share" ? null : "share")} aria-expanded={panel === "share"}
              className="rounded-md bg-accent px-3 py-1 font-medium text-accent-fg">Share</button>
            <button onClick={() => { if (window.confirm(`Delete “${dash.title}”? Its share links stop working.`)) remove.mutate(); }}
              className="text-xs text-danger underline">Delete</button>
          </div>)}
      </div>
      {create.isError && <p role="alert" className="text-sm text-danger">{friendly(create.error)}</p>}
      {patch.isError && <p role="alert" className="text-sm text-danger">{friendly(patch.error)}</p>}

      {!dash && !dq.isPending && !list.isPending && (
        <div className="rounded-xl border border-dashed border-border p-8 text-center">
          <p className="text-lg font-semibold">No dashboard yet</p>
          <p className="mt-1 text-sm text-muted">Ask a question, press <strong>Pin</strong> on the answer, and it lands on a dashboard you can filter, edit and share.</p>
          <button onClick={() => setTab("ask")} className="mt-3 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg">Go ask something</button>
        </div>)}

      {dash && (
        <>
          <TitleEditor key={dash.id + dash.version} title={dash.spec.title} onSave={(t) => void apply([{ op: "set_title", title: t }], `Renamed to “${t}”`).catch(() => undefined)} />
          <ChangesBanner dash={dash} dataVersion={ds.version} />
          <EditBox ds={ds} dash={dash} onChanged={setDash} />
          <FilterBar spec={dash.spec} kinds={kinds} labels={labels} values={values} onValues={setValues} scope={dash.id} version={ds.version}
            fetchValues={(f) => fieldValues(dash.id, f)} editable onAdd={addFilter}
            onRemove={(id) => void apply([{ op: "remove_filter", id }]).catch(() => undefined)} onSaveDefaults={saveDefaults} />
          {cross && (
            <p className="flex items-center gap-2 text-sm" role="status">
              <span className="rounded-full bg-surface-2 px-2.5 py-0.5">{labels[cross.field] ?? cross.field}: <strong>{String(cross.values[0])}</strong></span>
              <button onClick={() => setCross(null)} className="text-xs underline text-muted">Clear</button>
            </p>)}
          {dash.spec.tiles.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted">
              This dashboard is empty. Pin an answer from the <button className="underline" onClick={() => setTab("ask")}>Ask tab</button>, or type
              “add {editIdeas(ds).add}” above.</div>
          ) : (
            <div className={`grid items-start gap-3 ${tile || panel ? "lg:grid-cols-[1fr_300px]" : ""}`}>
              <Canvas spec={dash.spec} results={results} loading={res.isPending} kinds={kinds} editable cross={cross} onCross={onCross}
                selected={selected} onSelect={setSelected} onLayout={onLayout} onWhy={setWhyTile}
                onRemove={(id) => { setSelected(null); void apply([{ op: "remove_tile", id }], "Removed a chart").catch(() => undefined); }} />
              {panel === "share" ? <ShareDialog dashboardId={dash.id} onClose={() => setPanel(null)} />
                : tile && <Inspector key={`${tile.id}-${dash.version}`} tile={tile} semantic={ds.semantic} kinds={kinds} busy={patch.isPending}
                    error={patch.isError ? friendly(patch.error) : null} onClose={() => setSelected(null)}
                    onApply={(ops) => void apply(ops).catch(() => undefined)}
                    onRemove={() => { setSelected(null); void apply([{ op: "remove_tile", id: tile.id }], "Removed a chart").catch(() => undefined); }} />}
            </div>)}
          {whyTile && (
            <WhyDialog key={`${whyTile}-${JSON.stringify(body)}-${JSON.stringify(cross)}`} dashId={dash.id} tileId={whyTile}
              title={results?.find((t) => t.id === whyTile)?.chart.title ?? "this chart"} filters={body} cross={cross ? [cross] : []}
              onClose={() => setWhyTile(null)} />)}
          {dash.spec.tiles.length === 0 && panel === "share" && <ShareDialog dashboardId={dash.id} onClose={() => setPanel(null)} />}
          {res.isError && <p role="alert" className="text-sm text-danger">{friendly(res.error)}</p>}
          <p className="text-xs text-muted">Data v{ds.version} · dashboard v{dash.version} · {dash.description}</p>
        </>)}
    </section>
  );
}

function TitleEditor({ title, onSave }: { title: string; onSave: (t: string) => void }) {
  const [t, setT] = useState(title);
  const commit = () => { const v = t.trim(); if (v && v !== title) onSave(v.slice(0, 120)); else setT(title); };
  return (
    <input value={t} onChange={(e) => setT(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
      aria-label="Dashboard title" maxLength={120} className="w-full rounded-md bg-transparent px-1 text-xl font-semibold hover:bg-surface-2 focus:bg-surface-2" />
  );
}
