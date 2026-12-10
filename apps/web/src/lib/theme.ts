import { create } from "zustand";

type Theme = "light" | "dark";

function initial(): Theme {
  try {
    const t = localStorage.getItem("refract-theme");
    if (t === "light" || t === "dark") return t;
  } catch {}
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export const useTheme = create<{ theme: Theme; toggle: () => void }>((set, get) => ({
  theme: typeof document === "undefined" ? "light" : initial(),
  toggle: () => {
    const next: Theme = get().theme === "dark" ? "light" : "dark";
    document.documentElement.classList.toggle("dark", next === "dark");
    try { localStorage.setItem("refract-theme", next); } catch {}
    set({ theme: next });
  },
}));
