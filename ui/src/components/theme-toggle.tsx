"use client";

import * as React from "react";
import { Moon, Sun, Sparkles } from "lucide-react";
import { useTheme } from "next-themes";
import { Button } from "@/components/ui/button";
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

  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon" onClick={cycleTheme}>
            {theme === "light" && <Sun className="h-5 w-5" />}
            {theme === "dark" && <Moon className="h-5 w-5" />}
            {theme === "tokyo-night" && <Sparkles className="h-5 w-5 text-[#7aa2f7]" />}
            <span className="sr-only">Toggle theme</span>
          </Button>
        </TooltipTrigger>
        <TooltipContent>
          <p>Switch to {THEME_LABELS[nextTheme]}</p>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
