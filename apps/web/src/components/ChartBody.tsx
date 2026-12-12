import { lazy, Suspense } from "react";
import type { View } from "vega";
import { useTheme } from "../lib/theme";
import { fmt, toVegaLite } from "../lib/vega";
import type { ChartSpec } from "../lib/api";

const VegaLite = lazy(() => import("react-vega").then((m) => ({ default: m.VegaLite })));

export interface BodyData { chart: ChartSpec; columns: string[]; rows: unknown[][] }

export function DataTable({ columns, rows, max = "max-h-72" }: { columns: string[]; rows: unknown[][]; max?: string }) {
  return (
    <div className={`${max} overflow-auto`}>
      <table className="w-full text-left text-sm">
        <thead className="sticky top-0 bg-surface text-muted">
          <tr>{columns.map((c) => <th key={c} className="py-1 pr-3">{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-border">{r.map((v, j) => <td key={j} className="py-1 pr-3">{fmt(v)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Renders a chart/number/table from a result. Shared by answer cards and dashboard tiles.
 *  `onPick(field, value)` makes marks clickable (cross-filtering); `onView` hands back the Vega view (PNG export). */
export function ChartBody({ data, height = 260, fit = false, kpiClass = "py-4 text-4xl", onPick, pickField, onView, label }: {
  data: BodyData; height?: number; fit?: boolean; kpiClass?: string; label?: string;
  pickField?: string | null; onPick?: (field: string, value: string | number | boolean) => void; onView?: (v: View | null) => void;
}) {
  useTheme((s) => s.theme); // re-render (and re-theme the chart) when the theme flips
  const { chart, columns, rows } = data;
  if (chart.mark === "kpi" && rows[0]) {
    const i = columns.indexOf(chart.y ?? columns[0]);
    return <p className={`${kpiClass} font-semibold text-accent`} aria-label={label}>{fmt(rows[0][i < 0 ? 0 : i])}</p>;
  }
  const spec = toVegaLite({ chart, columns, rows: rows as never }, height, fit);
  if (spec) {
    return (
      <div className={`w-full ${pickField ? "cursor-pointer" : ""}`} style={{ minHeight: fit ? undefined : height, height: fit ? height : undefined }} role="img"
        aria-label={`${label ?? "Chart"}: ${chart.mark} chart of ${rows.length} row${rows.length === 1 ? "" : "s"} (${columns.join(", ")}). The same numbers are available as a table: use View data.`}>
        <Suspense fallback={<p className="text-sm text-muted">Loading chart…</p>}>
          <VegaLite spec={spec as never} actions={false} style={{ width: "100%" }}
            onNewView={(view) => {
              onView?.(view);
              if (pickField && onPick) {
                view.addEventListener("click", (_e, item) => {
                  const v = (item?.datum as Record<string, unknown> | undefined)?.[pickField];
                  if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") onPick(pickField, v);
                });
              }
            }} />
        </Suspense>
      </div>
    );
  }
  return <DataTable columns={columns} rows={rows} />;
}
