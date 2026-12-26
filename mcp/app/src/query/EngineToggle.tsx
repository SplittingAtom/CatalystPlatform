import { QIcon } from "./icons";
import { ENGINE_LABELS, type Engine } from "./model";

const ENGINES: readonly { engine: Engine; icon: "cpu" | "zap"; hint: string }[] = [
  { engine: "duckdb", icon: "cpu", hint: "Python + DuckDB backend" },
  { engine: "datafusion", icon: "zap", hint: "Rust + DataFusion backend (faster for large datasets)" },
];

/** DuckDB | DataFusion segmented toggle, styled like the Catalyst Query tool (blue / orange). */
export function EngineToggle({ engine, disabled, onChange }: { engine: Engine; disabled: boolean; onChange: (e: Engine) => void }) {
  return (
    <div class="engine-toggle" role="group" aria-label="Engine">
      {ENGINES.map(({ engine: e, icon, hint }) => (
        <button key={e} type="button" class={`engine-btn ${e} ${engine === e ? "on" : ""}`} aria-pressed={engine === e}
          aria-label={ENGINE_LABELS[e]} title={hint} disabled={disabled} onClick={() => onChange(e)}>
          <QIcon name={icon} title={ENGINE_LABELS[e]} /> {ENGINE_LABELS[e]}
        </button>
      ))}
    </div>
  );
}
