"use client";

import { useEffect, useState } from "react";

export type CatalystTheme = "light" | "dark" | "tokyo-night";
const THEMES: CatalystTheme[] = ["light", "dark", "tokyo-night"];
const STORAGE_KEY = "catalyst-theme";

const ICON: Record<CatalystTheme, string> = { light: "☀", dark: "☾", "tokyo-night": "✦" };
const NEXT_LABEL: Record<CatalystTheme, string> = {
  light: "Switch to Dark",
  dark: "Switch to Tokyo Night",
  "tokyo-night": "Switch to Light",
};

/** Read the persisted theme (falls back to dark). Safe on the server. */
export function readTheme(): CatalystTheme {
  if (typeof window === "undefined") return "dark";
  const t = window.localStorage.getItem(STORAGE_KEY) as CatalystTheme | null;
  return t && THEMES.includes(t) ? t : "dark";
}

/** Apply a theme by stamping the class on <html> (matches the Data Lake). */
export function applyTheme(theme: CatalystTheme): void {
  if (typeof document === "undefined") return;
  const el = document.documentElement;
  el.classList.remove("light", "dark", "tokyo-night");
  el.classList.add(theme);
  try {
    window.localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    /* ignore */
  }
}

/**
 * Theme switcher cycling Light → Dark → Tokyo Night, shared by all Catalyst
 * apps. The three themes are the class variants in the design-token CSS.
 */
export function ThemeToggle({ className }: { className?: string }) {
  const [theme, setTheme] = useState<CatalystTheme>("dark");

  useEffect(() => {
    const current = readTheme();
    setTheme(current);
    applyTheme(current);
  }, []);

  const cycle = () => {
    const next = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
    setTheme(next);
    applyTheme(next);
  };

  return (
    <button
      onClick={cycle}
      title={NEXT_LABEL[theme]}
      aria-label={NEXT_LABEL[theme]}
      className={
        className ??
        "inline-flex h-9 w-9 items-center justify-center rounded-lg bg-muted text-muted-foreground hover:text-foreground transition-colors"
      }
    >
      <span className="text-base leading-none">{ICON[theme]}</span>
    </button>
  );
}
