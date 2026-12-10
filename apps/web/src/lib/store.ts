import { create } from "zustand";
import type { Answer, Dataset, StepEvent } from "./api";

export interface Turn {
  id: string;
  question: string;
  steps: StepEvent[];
  status: "running" | "done" | "clarify" | "error";
  answer?: Answer;
  message?: string;
}

interface State {
  dataset: Dataset | null;
  turns: Turn[];
  setDataset: (d: Dataset | null) => void;
  addTurn: (t: Turn) => void;
  patchTurn: (id: string, p: Partial<Turn> | ((t: Turn) => Partial<Turn>)) => void;
}

export const useApp = create<State>((set) => ({
  dataset: null,
  turns: [],
  setDataset: (dataset) => set({ dataset, turns: [] }),
  addTurn: (t) => set((s) => ({ turns: [t, ...s.turns] })),
  patchTurn: (id, p) =>
    set((s) => ({ turns: s.turns.map((t) => (t.id === id ? { ...t, ...(typeof p === "function" ? p(t) : p) } : t)) })),
}));
