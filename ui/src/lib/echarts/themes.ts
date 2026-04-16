/**
 * ECharts themes for Catalyst
 */

import type { EChartsOption } from "./index";

// Color palettes
export const lightColors = [
  "#5470c6", // blue
  "#91cc75", // green
  "#fac858", // yellow
  "#ee6666", // red
  "#73c0de", // cyan
  "#3ba272", // teal
  "#fc8452", // orange
  "#9a60b4", // purple
  "#ea7ccc", // pink
];

export const darkColors = [
  "#4fc3f7", // ice cyan (Rehoboam primary)
  "#66bb6a", // green
  "#ffa726", // amber
  "#ef5350", // red alert
  "#26c6da", // teal
  "#ab47bc", // purple
  "#81d4fa", // light cyan
  "#ffca28", // gold
  "#ce93d8", // lavender
];

// Tokyo Night color palette
export const tokyoNightColors = [
  "#7aa2f7", // blue
  "#9ece6a", // green
  "#e0af68", // yellow
  "#f7768e", // red
  "#7dcfff", // cyan
  "#73daca", // teal
  "#ff9e64", // orange
  "#bb9af7", // purple
  "#c0caf5", // light
];

// Base theme options
const baseTheme: Partial<EChartsOption> = {
  animation: true,
  animationDuration: 300,
  tooltip: {
    trigger: "axis",
    axisPointer: {
      type: "shadow",
    },
  },
  legend: {
    bottom: 0,
    itemWidth: 14,
    itemHeight: 14,
    textStyle: {
      fontSize: 12,
    },
  },
  grid: {
    left: "3%",
    right: "4%",
    bottom: "15%",
    top: "10%",
    containLabel: true,
  },
};

// Light theme
export const lightTheme: Partial<EChartsOption> = {
  ...baseTheme,
  color: lightColors,
  backgroundColor: "transparent",
  textStyle: {
    color: "#374151", // gray-700
  },
  title: {
    textStyle: {
      color: "#111827", // gray-900
    },
    subtextStyle: {
      color: "#6b7280", // gray-500
    },
  },
  legend: {
    ...(baseTheme.legend as object || {}),
    textStyle: {
      color: "#374151",
      fontSize: 12,
    },
  },
  tooltip: {
    ...(baseTheme.tooltip as object || {}),
    backgroundColor: "rgba(255, 255, 255, 0.95)",
    borderColor: "#e5e7eb",
    textStyle: {
      color: "#374151",
    },
  },
  xAxis: {
    axisLine: {
      lineStyle: {
        color: "#d1d5db",
      },
    },
    axisLabel: {
      color: "#6b7280",
    },
    splitLine: {
      lineStyle: {
        color: "#f3f4f6",
      },
    },
  },
  yAxis: {
    axisLine: {
      lineStyle: {
        color: "#d1d5db",
      },
    },
    axisLabel: {
      color: "#6b7280",
    },
    splitLine: {
      lineStyle: {
        color: "#f3f4f6",
      },
    },
  },
};

// Dark theme
export const darkTheme: Partial<EChartsOption> = {
  ...baseTheme,
  color: darkColors,
  backgroundColor: "transparent",
  textStyle: {
    color: "#c8d2e0",
  },
  title: {
    textStyle: {
      color: "#e0e6f0",
    },
    subtextStyle: {
      color: "#6b7694",
    },
  },
  legend: {
    ...(baseTheme.legend as object || {}),
    textStyle: {
      color: "#c8d2e0",
      fontSize: 12,
    },
  },
  tooltip: {
    ...(baseTheme.tooltip as object || {}),
    backgroundColor: "rgba(12, 15, 24, 0.95)",
    borderColor: "rgba(79, 195, 247, 0.15)",
    textStyle: {
      color: "#c8d2e0",
    },
  },
  xAxis: {
    axisLine: {
      lineStyle: {
        color: "rgba(79, 195, 247, 0.15)",
      },
    },
    axisLabel: {
      color: "#6b7694",
    },
    splitLine: {
      lineStyle: {
        color: "rgba(79, 195, 247, 0.06)",
      },
    },
  },
  yAxis: {
    axisLine: {
      lineStyle: {
        color: "rgba(79, 195, 247, 0.15)",
      },
    },
    axisLabel: {
      color: "#6b7694",
    },
    splitLine: {
      lineStyle: {
        color: "rgba(79, 195, 247, 0.06)",
      },
    },
  },
};

// Tokyo Night theme
export const tokyoNightTheme: Partial<EChartsOption> = {
  ...baseTheme,
  color: tokyoNightColors,
  backgroundColor: "transparent",
  textStyle: {
    color: "#a9b1d6", // light lavender
  },
  title: {
    textStyle: {
      color: "#c0caf5",
    },
    subtextStyle: {
      color: "#565f89",
    },
  },
  legend: {
    ...(baseTheme.legend as object || {}),
    textStyle: {
      color: "#a9b1d6",
      fontSize: 12,
    },
  },
  tooltip: {
    ...(baseTheme.tooltip as object || {}),
    backgroundColor: "rgba(26, 27, 38, 0.95)",
    borderColor: "#292e42",
    textStyle: {
      color: "#c0caf5",
    },
  },
  xAxis: {
    axisLine: {
      lineStyle: {
        color: "#3b4261",
      },
    },
    axisLabel: {
      color: "#565f89",
    },
    splitLine: {
      lineStyle: {
        color: "#292e42",
      },
    },
  },
  yAxis: {
    axisLine: {
      lineStyle: {
        color: "#3b4261",
      },
    },
    axisLabel: {
      color: "#565f89",
    },
    splitLine: {
      lineStyle: {
        color: "#292e42",
      },
    },
  },
};

/**
 * Get theme options based on current theme name
 */
export function getThemeOptions(theme: string): Partial<EChartsOption> {
  switch (theme) {
    case "dark":
      return darkTheme;
    case "tokyo-night":
      return tokyoNightTheme;
    case "light":
    default:
      return lightTheme;
  }
}
