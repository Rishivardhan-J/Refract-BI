import { useRef, useState } from "react";
import ReactGridLayout, { useContainerWidth, verticalCompactor } from "react-grid-layout";
import "react-grid-layout/css/styles.css";
import type { View } from "vega";
import type { CrossFilter, TileResult } from "../../lib/api";
import { crossField, csvOf, download, downloadText, fileSafe, type GridItem, type Kinds } from "../../lib/dash";
import type { DashboardSpec, TileSpec } from "../../lib/spec";
import { ChartBody, DataTable } from "../ChartBody";
import { Popover } from "../Popover";
import { VerificationBadge } from "../VerificationBadge";

const ROW = 56, MARGIN = 10;

interface Props {
  spec: DashboardSpec;
  results: TileResult[] | undefined;
  loading: boolean;
  kinds: Kinds;
  editable: boolean;
  cross: CrossFilter | null;
  onCross: (tile: string, field: string, value: string | number | boolean) => void;
  selected: string | null;
  onSelect?: (id: string | null) => void;
  onLayout?: (grid: GridItem[]) => void;
  onRemove?: (id: string) => void;
  onWhy?: (id: string) => void;
}

export function Canvas(p: Props) {
  const { width, containerRef, mounted } = useContainerWidth();
  const views = useRef<Record<string, View | null>>({});
  const byId = new Map((p.results ?? []).map((r) => [r.id, r]));
  // phones: one column, in reading order, no drag/resize (12 columns in 360px would make unreadable slivers)
  const narrow = mounted && width < 640;
  let y = 0;
  const layout = p.spec.tiles.map((t) => {
    if (!narrow) return { i: t.id, ...t.layout, minW: 2, minH: 2 };
    const h = Math.max(t.layout.h, 4);
    const item = { i: t.id, x: 0, y, w: 12, h, static: true };
    y += h;
    return item;
  });
  const grid = (l: readonly { i: string; x: number; y: number; w: number; h: number }[]) =>
    p.onLayout?.(l.map(({ i, x, y, w, h }) => ({ i, x, y, w, h })));

  return (
    <div ref={containerRef as React.RefObject<HTMLDivElement>} className="min-w-0">
      {mounted && (
        <ReactGridLayout width={width} layout={layout} compactor={verticalCompactor}
          gridConfig={{ cols: 12, rowHeight: ROW, margin: [MARGIN, MARGIN], containerPadding: [0, 0], maxRows: Infinity }}
          dragConfig={{ enabled: p.editable && !narrow, bounded: false, handle: ".tile-handle", cancel: ".no-drag" }}
          resizeConfig={{ enabled: p.editable && !narrow }}
          onDragStop={(l) => !narrow && grid(l)} onResizeStop={(l) => !narrow && grid(l)}>
          {p.spec.tiles.map((t, i) => (
            <div key={t.id}>
              <TileCard tile={t} index={i + 1} res={byId.get(t.id)} loading={p.loading} kinds={p.kinds} editable={p.editable}
                cross={p.cross} selected={p.selected === t.id} onSelect={p.onSelect} onRemove={p.onRemove} onCross={p.onCross} onWhy={p.onWhy}
                onView={(v) => { views.current[t.id] = v; }} getView={() => views.current[t.id] ?? null} />
            </div>
          ))}
        </ReactGridLayout>
      )}
    </div>
  );
}

const ICON = "h-4 w-4 fill-none stroke-current stroke-2 [stroke-linecap:round] [stroke-linejoin:round]";
const icons = {
  table: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 10h18M9 4v16" /></svg>,
  chart: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></svg>,
  edit: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4" /></svg>,
  more: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><path d="M12 5v.01M12 12v.01M12 19v.01" /></svg>,
  close: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><path d="M6 6l12 12M18 6L6 18" /></svg>,
  why: <svg viewBox="0 0 24 24" className={ICON} aria-hidden><circle cx="12" cy="12" r="9" /><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17v.01" /></svg>,
};
const ib = "rounded p-1 text-muted hover:bg-surface-2 hover:text-fg";

function TileCard({ tile, index, res, loading, kinds, editable, cross, selected, onSelect, onRemove, onCross, onWhy, onView, getView }: {
  tile: TileSpec; index: number; res?: TileResult; loading: boolean; kinds: Kinds; editable: boolean; cross: CrossFilter | null;
  selected: boolean; onSelect?: (id: string | null) => void; onRemove?: (id: string) => void; onWhy?: (id: string) => void;
  onCross: (tile: string, field: string, value: string | number | boolean) => void;
  onView: (v: View | null) => void; getView: () => View | null;
}) {
  const [asTable, setAsTable] = useState(false);
  const title = res?.chart.title ?? tile.chart.title ?? "Untitled";
  const rows = res?.rows ?? [], columns = res?.columns ?? [];
  const h = tile.layout.h * ROW + (tile.layout.h - 1) * MARGIN;
  const chartH = Math.max(110, Math.max(h, 4 * ROW + 3 * MARGIN) - 92); // header + footer + padding
  const pick = crossField(tile, kinds);
  const v = res?.verification;
  const isSource = cross?.source_tile === tile.id;
  const png = rows.length > 0 && !asTable && ["bar", "line", "area"].includes(res?.chart.mark ?? "");

  const exportCsv = () => downloadText(`${fileSafe(title)}.csv`, csvOf(columns, rows));
  const exportPng = async () => {
    const view = getView();
    if (view) download(`${fileSafe(title)}.png`, await view.toImageURL("png", 2));
  };

  return (
    <article aria-label={title}
      className={`flex h-full flex-col overflow-hidden rounded-xl border bg-surface ${selected ? "border-accent ring-1 ring-accent" : isSource ? "border-accent/60" : "border-border"}`}>
      <header className={`tile-handle flex items-center justify-between gap-1 border-b border-border py-1 pr-1 pl-3 ${editable ? "cursor-grab active:cursor-grabbing" : ""}`}>
        <h3 className="min-w-0 truncate text-sm font-medium" title={title}><span className="mr-1.5 text-xs font-normal text-muted">#{index}</span>{title}</h3>
        <div className="no-drag flex shrink-0 items-center">
          {rows.length > 0 && (
            <button onClick={() => setAsTable((x) => !x)} aria-pressed={asTable} aria-label={`Show ${title} as a data table`} title={asTable ? "Show the chart" : "Show the data table"} className={ib}>
              {asTable ? icons.chart : icons.table}</button>)}
          {rows.length > 0 && (
            <Popover bare align="right" ariaLabel={`Export ${title}`} title="Export" className={ib} label={icons.more}>
              {(close) => (
                <div className="flex flex-col text-sm">
                  <button onClick={() => { exportCsv(); close(); }} aria-label={`Export ${title} as CSV`} className="rounded px-2 py-1 text-left hover:bg-surface-2">Download CSV</button>
                  {png && <button onClick={() => { void exportPng(); close(); }} aria-label={`Export ${title} as PNG`} className="rounded px-2 py-1 text-left hover:bg-surface-2">Download PNG</button>}
                </div>)}
            </Popover>)}
          {onWhy && res && !res.error && rows.length > 0 && (
            <button onClick={() => onWhy(tile.id)} aria-label={`Why did ${title} change?`} title="Why did this change?" className={ib}>{icons.why}</button>)}
          {editable && onSelect && <button onClick={() => onSelect(tile.id)} aria-label={`Edit ${title}`} title="Edit this chart" className={ib}>{icons.edit}</button>}
          {editable && onRemove && <button onClick={() => onRemove(tile.id)} aria-label={`Remove ${title}`} title="Remove" className={`${ib} hover:text-danger`}>{icons.close}</button>}
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-auto px-3 py-1.5">
        {!res && loading && <p className="text-sm text-muted" role="status">Loading…</p>}
        {res?.error && <p role="alert" className="text-sm text-danger">{res.error}</p>}
        {res && !res.error && (rows.length === 0
          ? <p className="text-sm text-muted">No rows match the current filters.</p>
          : asTable ? <DataTable columns={columns} rows={rows} max="max-h-full" />
          : <ChartBody data={{ chart: res.chart, columns, rows }} height={chartH} fit kpiClass="py-2 text-4xl" label={title}
              pickField={pick} onPick={(f, val) => onCross(tile.id, f, val)} onView={onView} />)}
      </div>
      <footer className="flex flex-wrap items-center gap-x-3 border-t border-border px-3 py-1 text-xs text-muted">
        {v && <VerificationBadge status={v.status} reason={v.reason} />}
        {res && !res.error && <span>{rows.length} row{rows.length === 1 ? "" : "s"}{res.truncated ? " (first rows only)" : ""}</span>}
        {pick && rows.length > 0 && !asTable && (
          <>
            <span>Click a mark to filter the others</span>
            <Popover bare ariaLabel={`Filter by value: ${title}`} title="Filter the other charts by a value from this chart"
              className="rounded px-1 text-xs underline hover:text-fg" label="Filter by value">
              {(close) => (
                <div className="flex max-h-56 flex-col overflow-auto text-sm">
                  {[...new Set(rows.map((r) => r[columns.indexOf(pick)]))].filter((v) => v != null).slice(0, 30).map((v) => {
                    const on = isSource && cross?.values[0] === v;
                    return (
                      <button key={String(v)} aria-pressed={on} onClick={() => { onCross(tile.id, pick, v as string | number | boolean); close(); }}
                        className={`rounded px-2 py-1 text-left hover:bg-surface-2 ${on ? "font-semibold text-accent" : ""}`}>{String(v)}</button>);
                  })}
                </div>)}
            </Popover>
          </>)}
        {res?.notes?.map((n) => <span key={n}>{n}</span>)}
      </footer>
    </article>
  );
}

export { DataTable };
