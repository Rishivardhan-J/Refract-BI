import { create } from "zustand";
import type { Answer, Dataset, Refraction, RunEvent, StepEvent } from "./api";

export interface Turn {
  id: string;
  runId: string; // the run currently feeding this turn (changes when a reading is chosen)
  question: string;
  steps: StepEvent[];
  status: "running" | "done" | "clarify" | "refract" | "error";
  answer?: Answer;
  refraction?: Refraction;
  message?: string;
}

/** Fold one run event into a turn. Pure, so the event protocol is unit-testable. */
export function applyEvent(t: Turn, e: RunEvent): Partial<Turn> {
  switch (e.type) {
    case "step":
      return { steps: [...t.steps.filter((s) => s.name !== e.data.name), e.data] };
    case "answer":
      return { status: "done", answer: e.data, refraction: undefined };
    case "refract":
      return { status: "refract", refraction: e.data };
    case "clarify":
      return { status: "clarify", message: e.data.message };
    default:
      return { status: "error", message: e.data.message };
  }
}

interface State {
  dataset: Dataset | null;
  turns: Turn[];
  setDataset: (d: Dataset | null) => void;
  /** Same dataset, new version (clean/undo/refresh): keep the conversation. */
  updateDataset: (d: Dataset) => void;
  addTurn: (t: Turn) => void;
  patchTurn: (id: string, p: Partial<Turn> | ((t: Turn) => Partial<Turn>)) => void;
}

export const useApp = create<State>((set) => ({
  dataset: null,
  turns: [],
  setDataset: (dataset) => set({ dataset, turns: [] }),
  updateDataset: (dataset) => set({ dataset }),
  addTurn: (t) => set((s) => ({ turns: [t, ...s.turns] })),
  patchTurn: (id, p) =>
    set((s) => ({ turns: s.turns.map((t) => (t.id === id ? { ...t, ...(typeof p === "function" ? p(t) : p) } : t)) })),
}));
