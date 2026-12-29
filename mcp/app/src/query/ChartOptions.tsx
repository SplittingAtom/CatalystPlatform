import { QIcon } from "./icons";
import { CHART_TYPES, PRESET_COLORS, seriesColor, type ChartConfig, type XSort } from "./chart";

interface Props {
  config: ChartConfig;
  columns: readonly string[];
  numeric: readonly string[];
  onChange: (next: ChartConfig) => void;
  onClose: () => void;
}

const NEXT_SORT: Record<XSort, XSort> = { none: "asc", asc: "desc", desc: "none" };
const SORT_LABEL: Record<XSort, string> = { none: "Unsorted", asc: "Ascending", desc: "Descending" };

/** The chart tools, in a panel that drops down over the chart so the chart keeps the full width (CAT-296). */
export function ChartOptions({ config, columns, numeric, onChange, onClose }: Props) {
  const set = (patch: Partial<ChartConfig>) => onChange({ ...config, ...patch });
  const { type } = config;
  const isPie = type === "pie";
  const isHeat = type === "heatmap";
  const isBarLine = type === "bar" || type === "line";
  const addable = numeric.filter((n) => !config.ys.includes(n));

  return (
    <section id="lq-chart-options" class="chart-options" role="region" aria-label="Chart options"
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div class="co-row">
        <span class="co-label">Type</span>
        <div class="seg">
          {CHART_TYPES.map((t) => (
            <button key={t.type} type="button" class={type === t.type ? "on" : ""} aria-pressed={type === t.type} aria-label={t.label}
              onClick={() => set({ type: t.type })}>{t.label}</button>
          ))}
        </div>
        <button type="button" class="ghost co-close" aria-label="Close chart options" onClick={onClose}><QIcon name="close" title="Close" /></button>
      </div>
      <div class="co-row">
        <label class="co-label" for="co-x">{isPie ? "Label" : "X axis"}</label>
        <select id="co-x" aria-label={isPie ? "Label" : "X axis"} value={config.x ?? ""} onChange={(e) => {
          const x = (e.target as HTMLSelectElement).value || null;
          // A heatmap cannot use one column for both axes: drop a clashing row category.
          set({ x, ...(x !== null && x === config.yCategory ? { yCategory: null } : {}) });
        }}>
          {columns.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        {isBarLine && (
          <button type="button" class="ghost co-sort" aria-label={`X axis order: ${SORT_LABEL[config.xSort]}`} title="Sort the X axis"
            onClick={() => set({ xSort: NEXT_SORT[config.xSort] })}>
            <QIcon name={config.xSort === "asc" ? "sortAsc" : config.xSort === "desc" ? "sortDesc" : "sortNone"} title={SORT_LABEL[config.xSort]} /> {SORT_LABEL[config.xSort]}
          </button>
        )}
      </div>
      {isBarLine && (
        <div class="co-row co-series">
          <span class="co-label">Y series</span>
          {config.ys.map((y, i) => (
            <span key={y} class="chip">
              <input type="color" aria-label={`Colour of ${y}`} value={seriesColor(config, y, i)}
                onInput={(e) => set({ colors: { ...config.colors, [y]: (e.target as HTMLInputElement).value } })} />
              {y}
              <button type="button" class="ghost" aria-label={`Remove ${y}`} onClick={() => set({ ys: config.ys.filter((v) => v !== y) })}>
                <QIcon name="close" title={`Remove ${y}`} />
              </button>
            </span>
          ))}
          {addable.length > 0 && (
            <select aria-label="Add series" value="" onChange={(e) => {
              const v = (e.target as HTMLSelectElement).value;
              if (v) set({ ys: [...config.ys, v], colors: config.colors[v] ? config.colors : { ...config.colors, [v]: PRESET_COLORS[config.ys.length % PRESET_COLORS.length] ?? "#5470c6" } });
            }}>
              <option value="">+ Add series</option>
              {addable.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          )}
        </div>
      )}
      {isHeat && (
        <div class="co-row">
          <label class="co-label" for="co-y">Y axis</label>
          <select id="co-y" aria-label="Y axis" value={config.yCategory ?? ""} onChange={(e) => set({ yCategory: (e.target as HTMLSelectElement).value || null })}>
            <option value="">—</option>
            {columns.filter((c) => c !== config.x).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
      )}
      {(isPie || isHeat) && (
        <div class="co-row">
          <label class="co-label" for="co-v">Value</label>
          <select id="co-v" aria-label="Value" value={config.value ?? ""} onChange={(e) => set({ value: (e.target as HTMLSelectElement).value || null })}>
            <option value="">—</option>
            {numeric.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </div>
      )}
      <div class="co-row co-checks">
        {!isHeat && <label><input type="checkbox" checked={config.legend} onChange={(e) => set({ legend: (e.target as HTMLInputElement).checked })} /> Legend</label>}
        {type === "line" && <label><input type="checkbox" checked={config.smooth} onChange={(e) => set({ smooth: (e.target as HTMLInputElement).checked })} /> Smooth</label>}
        {isBarLine && <label><input type="checkbox" checked={config.stacked} onChange={(e) => set({ stacked: (e.target as HTMLInputElement).checked })} /> Stacked</label>}
      </div>
    </section>
  );
}
