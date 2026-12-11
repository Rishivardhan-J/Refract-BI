import { describe, expect, it } from "vitest";
import type { Answer, RunEvent } from "./api";
import { applyEvent, type Turn } from "./store";

const base: Turn = { id: "a", runId: "a", question: "q", steps: [], status: "running" };
const opt = { label: "L", chart: { mark: "bar" }, columns: ["x"], rows: [[1]], explanation: [], assumptions: [] };

describe("applyEvent", () => {
  it("replaces a step with the same name", () => {
    const t = { ...base, steps: [{ name: "interpret", status: "running", label: "…" }] };
    const p = applyEvent(t, { type: "step", data: { name: "interpret", status: "done", label: "ok" } });
    expect(p.steps).toEqual([{ name: "interpret", status: "done", label: "ok" }]);
  });
  it("shows the refraction and clears it when the answer arrives", () => {
    const r = applyEvent(base, { type: "refract", data: { question: "q", term: "average", options: [opt, opt] } } as RunEvent);
    expect(r.status).toBe("refract");
    expect(r.refraction?.options).toHaveLength(2);
    const a = applyEvent({ ...base, ...r } as Turn, { type: "answer", data: { title: "t" } as Answer });
    expect(a.status).toBe("done");
    expect(a.refraction).toBeUndefined();
  });
  it("maps errors and clarifications", () => {
    expect(applyEvent(base, { type: "error", data: { message: "boom" } })).toEqual({ status: "error", message: "boom" });
    expect(applyEvent(base, { type: "clarify", data: { message: "which?" } }).status).toBe("clarify");
  });
});
