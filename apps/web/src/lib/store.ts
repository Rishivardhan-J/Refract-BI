import { create } from "zustand";
import type { Answer, Dataset, Refraction, RunEvent, StepEvent, WhyEvent } from "./api";

export interface Turn {
  id: string;
  runId: string; // the run currently feeding this turn (changes when a reading is chosen)
  question: string;
  steps: StepEvent[];
  status: "running" | "done" | "clarify" | "refract" | "error";
  answer?: Answer;
  why?: WhyEvent;
  refraction?: Refraction;
  message?: string;
  choices?: { name: string; label: string }[]; // clarify: the measures the user can pick from
}

/** Fold one run event into a turn. Pure, so the event protocol is unit-testable. */
export function applyEvent(t: Turn, e: RunEvent): Partial<Turn> {
  switch (e.type) {
    case "step":
      return { steps: [...t.steps.filter((s) => s.name !== e.data.name), e.data] };
    case "answer":
      return { status: "done", answer: e.data, refraction: undefined };
    case "why":
      return { status: "done", why: e.data, answer: undefined, refraction: undefined };
    case "refract":
      return { status: "refract", refraction: e.data };
    case "clarify":
      return { status: "clarify", message: e.data.message, choices: e.data.metrics?.slice(0, 6) };
    default:
      return { status: "error", message: e.data.message };
  }
}

export type Tab = "ask" | "clean" | "dashboards" | "feedback";

interface State {
  dataset: Dataset | null;
  turns: Turn[];
  tab: Tab;
  dashId: string | null; // the dashboard open in the Dashboards tab
  tour: boolean; // the 60-second guided tour is running
  setTour: (on: boolean) => void;
  setTab: (t: Tab) => void;
  openDashboard: (id: string) => void;
  setDashId: (id: string | null) => void;
  setDataset: (d: Dataset | null) => void;
  /** Same dataset, new version (clean/undo/refresh): keep the conversation. */
  updateDataset: (d: Dataset) => void;
  addTurn: (t: Turn) => void;
  patchTurn: (id: string, p: Partial<Turn> | ((t: Turn) => Partial<Turn>)) => void;
}

export const useApp = create<State>((set) => ({
  dataset: null,
  turns: [],
  tab: "ask",
  dashId: null,
  tour: false,
  setTour: (tour) => set({ tour }),
  setTab: (tab) => set({ tab }),
  openDashboard: (dashId) => set({ dashId, tab: "dashboards" }),
  setDashId: (dashId) => set({ dashId }),
  setDataset: (dataset) => set((s) => (s.dataset?.id === dataset?.id ? { dataset } : { dataset, turns: [], dashId: null, tour: false })),
  updateDataset: (dataset) => set({ dataset }),
  addTurn: (t) => set((s) => ({ turns: [t, ...s.turns] })),
  patchTurn: (id, p) =>
    set((s) => ({ turns: s.turns.map((t) => (t.id === id ? { ...t, ...(typeof p === "function" ? p(t) : p) } : t)) })),
}));
