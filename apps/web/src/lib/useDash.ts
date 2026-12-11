import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getDashboard, patchDashboard, type Dashboard } from "./api";
import type { SpecPatch } from "./spec";

/** Apply patches to a dashboard on its latest known version. A version conflict (another tab, a quick double edit) is
 *  retried once on the fresh head, which is safe for the commutative edits the UI makes (pin, move, rename). */
export function usePatch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { id: string; ops: SpecPatch[]; description: string }): Promise<Dashboard> => {
      const cached = qc.getQueryData<Dashboard>(["dashboard", v.id]) ?? (await getDashboard(v.id));
      try {
        return await patchDashboard(v.id, cached.version, v.ops, v.description);
      } catch (e) {
        if (!/dashboard is at v/.test((e as Error).message)) throw e;
        const fresh = await getDashboard(v.id);
        return patchDashboard(v.id, fresh.version, v.ops, v.description);
      }
    },
    onSuccess: (d) => {
      qc.setQueryData(["dashboard", d.id], d);
      void qc.invalidateQueries({ queryKey: ["dashboards"] });
    },
  });
}
