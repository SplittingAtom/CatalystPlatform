/**
 * Candlestick chart option builder (OHLC)
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildCandlestickOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 5) {
    return {};
  }

  // Determine OHLC fields
  const dateField = config.date_field || config.x_axis?.field || columns[0];
  const openField = config.open_field || columns[1];
  const closeField = config.close_field || columns[2];
  const lowField = config.low_field || columns[3];
  const highField = config.high_field || columns[4];

  const dates = data[dateField] as unknown[];
  const opens = data[openField] as number[];
  const closes = data[closeField] as number[];
  const lows = data[lowField] as number[];
  const highs = data[highField] as number[];

  // Build candlestick data as [open, close, low, high]
  const candlestickData = dates.map((_, i) => [
    opens[i],
    closes[i],
    lows[i],
    highs[i],
  ]);

  // Format dates for x-axis
  const dateLabels = dates.map((d) => {
    if (d instanceof Date) {
      return d.toLocaleDateString();
    }
    return String(d);
  });

  return {
    ...themeOptions,
    title: config.title
      ? {
          text: config.title,
          subtext: config.subtitle,
          left: "center",
        }
      : undefined,
    tooltip: {
      ...(themeOptions.tooltip as object || {}),
      trigger: "axis",
      axisPointer: {
        type: "cross",
      },
      formatter: (params: unknown) => {
        const p = params as Array<{
          name: string;
          data: [number, number, number, number];
        }>;
        if (!p || p.length === 0) return "";
        const item = p[0];
        const [open, close, low, high] = item.data;
        return `${item.name}<br/>
          Open: ${open}<br/>
          Close: ${close}<br/>
          Low: ${low}<br/>
          High: ${high}`;
      },
    },
    legend: {
      show: false,
    },
    grid: {
      ...(themeOptions.grid as object || {}),
      left: "10%",
      right: "10%",
      bottom: "20%",
    },
    xAxis: {
      type: "category",
      data: dateLabels,
      ...(themeOptions.xAxis as object),
      boundaryGap: true,
      axisLine: { onZero: false },
      axisLabel: {
        ...(themeOptions.xAxis as { axisLabel?: object })?.axisLabel,
        rotate: dates.length > 20 ? 45 : 0,
      },
    },
    yAxis: {
      type: "value",
      ...(themeOptions.yAxis as object),
      scale: true,
      splitArea: {
        show: true,
      },
    },
    dataZoom: [
      {
        type: "inside",
        start: dates.length > 50 ? 80 : 0,
        end: 100,
      },
      {
        show: true,
        type: "slider",
        bottom: "5%",
        start: dates.length > 50 ? 80 : 0,
        end: 100,
      },
    ],
    series: [
      {
        name: "Price",
        type: "candlestick",
        data: candlestickData,
        itemStyle: {
          color: "#ec0000", // Up color (close > open)
          color0: "#00da3c", // Down color (close < open)
          borderColor: "#ec0000",
          borderColor0: "#00da3c",
        },
      },
    ],
  };
}
