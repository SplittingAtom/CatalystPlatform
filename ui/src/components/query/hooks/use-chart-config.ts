import { useState, useMemo, useCallback } from "react";
import type { ChartConfig } from "@/types/charts";
import type { InlineChartConfig, InlineChartType, XAxisSort } from "../query-tab-types";

type ColumnCategory = "numeric" | "date" | "categorical";

interface ClassifiedColumn {
  name: string;
  type: string;
  category: ColumnCategory;
}

interface UseChartConfigOptions {
  schema: Array<{ name: string; type: string }>;
  initialConfig?: InlineChartConfig;
}

const NUMERIC_TYPES = new Set([
  "long", "int", "integer", "float", "double", "decimal", "bigint",
  "smallint", "tinyint", "number", "numeric", "real",
  "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64",
  "float16", "float32", "float64",
]);

const DATE_TYPES = new Set([
  "date", "timestamp", "timestamptz", "timestamp_ntz", "datetime",
]);

const NUMERIC_PREFIXES = ["decimal", "numeric"];

function classifyColumn(col: { name: string; type: string }): ColumnCategory {
  const lower = col.type.toLowerCase();
  if (NUMERIC_TYPES.has(lower)) return "numeric";
  if (DATE_TYPES.has(lower)) return "date";
  // Handle parameterized types like "decimal128(38, 0)"
  if (NUMERIC_PREFIXES.some((p) => lower.startsWith(p))) return "numeric";
  return "categorical";
}

function suggestConfig(columns: ClassifiedColumn[]): InlineChartConfig {
  const numeric = columns.filter((c) => c.category === "numeric");
  const date = columns.filter((c) => c.category === "date");
  const categorical = columns.filter((c) => c.category === "categorical");
  const nonNumeric = columns.filter((c) => c.category === "categorical" || c.category === "date");

  // date + numeric -> Line chart
  if (date.length > 0 && numeric.length > 0) {
    return {
      chartType: "line",
      xAxis: date[0].name,
      yAxis: [numeric[0].name],
      showLegend: true,
      smooth: false,
      stacked: false,
    };
  }

  // categorical + numeric -> Bar
  if (categorical.length > 0 && numeric.length > 0) {
    return {
      chartType: "bar",
      xAxis: categorical[0].name,
      yAxis: [numeric[0].name],
      showLegend: true,
      smooth: false,
      stacked: false,
    };
  }

  // Exactly 2 non-numeric + 1 numeric (pivot-table shape) -> Heatmap
  if (nonNumeric.length === 2 && numeric.length === 1 && columns.length === 3) {
    return {
      chartType: "heatmap",
      xAxis: nonNumeric[0].name,
      yAxis: [nonNumeric[1].name],
      valueField: numeric[0].name,
      showLegend: true,
      smooth: false,
      stacked: false,
    };
  }

  // fallback: first two columns
  const xCol = columns[0]?.name ?? null;
  const yCol = columns.length > 1 ? [columns[1].name] : [];

  return {
    chartType: "bar",
    xAxis: xCol,
    yAxis: yCol,
    showLegend: true,
    smooth: false,
    stacked: false,
  };
}

export function useChartConfig({ schema, initialConfig }: UseChartConfigOptions) {
  const classifiedColumns = useMemo(
    () => schema.map((col) => ({ ...col, category: classifyColumn(col) })),
    [schema]
  );

  const numericColumns = useMemo(
    () => classifiedColumns.filter((c) => c.category === "numeric"),
    [classifiedColumns]
  );

  const dateColumns = useMemo(
    () => classifiedColumns.filter((c) => c.category === "date"),
    [classifiedColumns]
  );

  const categoricalColumns = useMemo(
    () => classifiedColumns.filter((c) => c.category === "categorical"),
    [classifiedColumns]
  );

  const suggested = useMemo(() => suggestConfig(classifiedColumns), [classifiedColumns]);

  const [chartType, setChartType] = useState<InlineChartType>(
    initialConfig?.chartType ?? suggested.chartType
  );
  const [xAxis, setXAxis] = useState<string | null>(
    initialConfig?.xAxis ?? suggested.xAxis
  );
  const [xAxisSort, setXAxisSort] = useState<XAxisSort>(
    initialConfig?.xAxisSort ?? "none"
  );
  const [yAxis, setYAxis] = useState<string[]>(
    initialConfig?.yAxis ?? suggested.yAxis
  );
  const [seriesColors, setSeriesColors] = useState<Record<string, string>>(
    initialConfig?.seriesColors ?? {}
  );
  const [showLegend, setShowLegend] = useState(
    initialConfig?.showLegend ?? suggested.showLegend
  );
  const [smooth, setSmooth] = useState(
    initialConfig?.smooth ?? suggested.smooth
  );
  const [stacked, setStacked] = useState(
    initialConfig?.stacked ?? suggested.stacked
  );
  const [valueField, setValueField] = useState<string | null>(
    initialConfig?.valueField ?? suggested.valueField ?? null
  );

  /** Wrap setChartType to auto-populate heatmap fields when switching */
  const handleChartTypeChange = useCallback((newType: InlineChartType) => {
    setChartType(newType);
    if (newType === "heatmap") {
      // Auto-set valueField to first numeric column if not already set
      setValueField((prev) => {
        if (prev) return prev;
        const firstNumeric = classifiedColumns.find((c) => c.category === "numeric");
        return firstNumeric?.name ?? null;
      });
    }
  }, [classifiedColumns]);

  const addYAxis = useCallback((field: string) => {
    setYAxis((prev) => (prev.includes(field) ? prev : [...prev, field]));
  }, []);

  const removeYAxis = useCallback((field: string) => {
    setYAxis((prev) => prev.filter((f) => f !== field));
    setSeriesColors((prev) => {
      if (!(field in prev)) return prev;
      const { [field]: _, ...rest } = prev;
      return rest;
    });
  }, []);

  /** Move a Y-axis series up or down in the list (affects stacking order) */
  const moveYAxis = useCallback((field: string, direction: "up" | "down") => {
    setYAxis((prev) => {
      const idx = prev.indexOf(field);
      if (idx === -1) return prev;
      const targetIdx = direction === "up" ? idx - 1 : idx + 1;
      if (targetIdx < 0 || targetIdx >= prev.length) return prev;
      const next = [...prev];
      next[idx] = prev[targetIdx];
      next[targetIdx] = field;
      return next;
    });
  }, []);

  /** Set a color for a specific series field */
  const setSeriesColor = useCallback((field: string, color: string) => {
    setSeriesColors((prev) => ({ ...prev, [field]: color }));
  }, []);

  /** Cycle x-axis sort: none -> asc -> desc -> none */
  const cycleXAxisSort = useCallback(() => {
    setXAxisSort((prev) => {
      if (prev === "none") return "asc";
      if (prev === "asc") return "desc";
      return "none";
    });
  }, []);

  /** Convert InlineChartConfig -> full BI ChartConfig for ChartRenderer */
  const toChartConfig = useCallback((): ChartConfig => {
    const config: ChartConfig = {
      show_legend: showLegend,
      smooth,
      stacked,
    };

    if (chartType === "heatmap") {
      if (xAxis) config.x_category_field = xAxis;
      if (yAxis.length > 0) config.y_category_field = yAxis[0];
      if (valueField) config.heat_value_field = valueField;
      return config;
    }

    if (xAxis) {
      config.x_axis = { field: xAxis };
    }

    if (yAxis.length > 0) {
      config.y_axis = { field: yAxis[0] };
    }

    // Option builders use config.series exclusively when present (ignoring y_axis),
    // so include ALL y-axis fields in series when there are multiple.
    if (yAxis.length > 1) {
      config.series = yAxis.map((field) => ({ field }));
    }

    // Map seriesColors record to ordered colors array matching yAxis order
    const hasCustomColors = yAxis.some((f) => f in seriesColors);
    if (hasCustomColors) {
      config.colors = yAxis.map((f) => seriesColors[f] || "");
    }

    return config;
  }, [chartType, xAxis, yAxis, valueField, showLegend, smooth, stacked, seriesColors]);

  /** Serialize current state back to InlineChartConfig for persistence */
  const toInlineConfig = useCallback((): InlineChartConfig => {
    const cfg: InlineChartConfig = {
      chartType,
      xAxis,
      yAxis,
      showLegend,
      smooth,
      stacked,
    };
    if (xAxisSort !== "none") {
      cfg.xAxisSort = xAxisSort;
    }
    if (Object.keys(seriesColors).length > 0) {
      cfg.seriesColors = seriesColors;
    }
    if (valueField) {
      cfg.valueField = valueField;
    }
    return cfg;
  }, [chartType, xAxis, xAxisSort, yAxis, seriesColors, valueField, showLegend, smooth, stacked]);

  return {
    chartType,
    setChartType: handleChartTypeChange,
    xAxis,
    setXAxis,
    xAxisSort,
    setXAxisSort,
    cycleXAxisSort,
    yAxis,
    setYAxis,
    addYAxis,
    removeYAxis,
    moveYAxis,
    seriesColors,
    setSeriesColor,
    showLegend,
    setShowLegend,
    smooth,
    setSmooth,
    stacked,
    setStacked,
    valueField,
    setValueField,
    classifiedColumns,
    numericColumns,
    dateColumns,
    categoricalColumns,
    toChartConfig,
    toInlineConfig,
  };
}
