"use client";

import * as React from "react";
import { Moon, Sun, Sparkles } from "lucide-react";
import { useTheme } from "next-themes";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

const THEME_ORDER = ["light", "dark", "tokyo-night"] as const;
const THEME_LABELS: Record<string, string> = {
  light: "Light",
  dark: "Dark",
  "tokyo-night": "Tokyo Night",
};

export function ThemeToggle() {
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = React.useState(false);

  React.useEffect(() => {
    setMounted(true);
  }, []);

  if (!mounted) {
    return null;
  }

  const cycleTheme = () => {
    const currentIndex = THEME_ORDER.indexOf(theme as typeof THEME_ORDER[number]);
    const nextIndex = (currentIndex + 1) % THEME_ORDER.length;
    setTheme(THEME_ORDER[nextIndex]);
  };

  const nextTheme = THEME_ORDER[(THEME_ORDER.indexOf(theme as typeof THEME_ORDER[number]) + 1) % THEME_ORDER.length];
  const currentLabel = THEME_LABELS[theme as string] || "Theme";

  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            onClick={cycleTheme}
            className="inline-flex h-[calc(100%-1px)] items-center justify-center gap-1.5 rounded-md px-2 py-1 text-sm font-medium text-muted-foreground hover:text-foreground transition-colors"
          >
            {theme === "light" && <Sun className="h-4 w-4" />}
            {theme === "dark" && <Moon className="h-4 w-4" />}
            {theme === "tokyo-night" && <Sparkles className="h-4 w-4 text-[#7aa2f7]" />}
            <span>{currentLabel}</span>
          </button>
        </TooltipTrigger>
        <TooltipContent>
          <p>Switch to {THEME_LABELS[nextTheme]}</p>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
