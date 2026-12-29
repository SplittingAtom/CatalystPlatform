import { useEffect, useRef } from "preact/hooks";
import { createChart, type ChartHandle } from "./echarts";

/** Full-width ECharts canvas for an option; null shows `empty` instead (CAT-296). */
export function ChartView({ option, empty }: { option: object | null; empty: string }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<ChartHandle | null>(null);

  useEffect(() => {
    if (!el.current) return;
    const handle = createChart(el.current);
    chart.current = handle;
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => handle.resize()) : null;
    ro?.observe(el.current);
    return () => {
      ro?.disconnect();
      handle.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    if (option) chart.current?.setOption(option, true);
  }, [option]);

  return (
    <div class="chart-box">
      <div ref={el} class="chart-canvas" role="img" aria-label="Chart of the results" hidden={!option} />
      {!option && <p class="muted chart-empty">{empty}</p>}
    </div>
  );
}
