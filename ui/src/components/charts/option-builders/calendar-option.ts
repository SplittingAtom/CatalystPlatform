/**
 * Calendar heatmap chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildCalendarOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // Determine fields
  const dateField = config.calendar_date_field || config.x_axis?.field || columns[0];
  const valueField = config.calendar_value_field || config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const dates = data[dateField] as unknown[];
  const values = data[valueField] as number[];

  // Parse dates and build calendar data as [date, value]
  const calendarData: Array<[string, number]> = [];
  const years = new Set<number>();

  dates.forEach((d, i) => {
    let dateStr: string;
    let year: number;

    if (d instanceof Date) {
      dateStr = d.toISOString().split("T")[0];
      year = d.getFullYear();
    } else {
      dateStr = String(d).split("T")[0];
      year = parseInt(dateStr.split("-")[0], 10);
    }

    if (values[i] !== null && values[i] !== undefined) {
      calendarData.push([dateStr, values[i]]);
      years.add(year);
    }
  });

  // Determine year range
  const yearArray = Array.from(years).sort();
  const displayYear = config.calendar_year || yearArray[0] || new Date().getFullYear();

  // Filter data for the display year
  const filteredData = calendarData.filter((d) => d[0].startsWith(String(displayYear)));

  // Calculate min/max for visualMap
  const filteredValues = filteredData.map((d) => d[1]);
  const minValue = filteredValues.length > 0 ? Math.min(...filteredValues) : 0;
  const maxValue = filteredValues.length > 0 ? Math.max(...filteredValues) : 100;

  return {
    ...themeOptions,
    title: config.title
      ? {
          text: config.title,
          subtext: config.subtitle || `Year: ${displayYear}`,
          left: "center",
        }
      : undefined,
    tooltip: {
      ...(themeOptions.tooltip as object || {}),
      formatter: (params: unknown) => {
        const p = params as { data: [string, number] };
        return `${p.data[0]}: ${p.data[1]}`;
      },
    },
    visualMap: {
      min: minValue,
      max: maxValue,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: "5%",
    },
    calendar: {
      top: config.title ? 80 : 50,
      left: 30,
      right: 30,
      cellSize: ["auto", 15],
      range: displayYear,
      itemStyle: {
        borderWidth: 0.5,
      },
      yearLabel: { show: true },
      dayLabel: {
        firstDay: 0,
        nameMap: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
      },
      monthLabel: {
        nameMap: "en",
      },
    },
    series: [
      {
        type: "heatmap",
        coordinateSystem: "calendar",
        data: filteredData,
        label: {
          show: config.show_labels,
        },
        emphasis: {
          itemStyle: {
            shadowBlur: 10,
            shadowColor: "rgba(0, 0, 0, 0.5)",
          },
        },
      },
    ],
  };
}
