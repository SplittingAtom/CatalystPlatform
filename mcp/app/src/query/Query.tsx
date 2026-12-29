import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "../bridge";
import { Icon } from "../icons";
import { EngineToggle } from "./EngineToggle";
import type { ChartConfig } from "./chart";
import { Results, type View } from "./Results";
import { DEFAULT_ENGINE, MAX_SQL_LENGTH, TYPING_PUBLISH_MS, engineTool, queryContextFor, queryResultOf, sendToChatText, type Engine, type Opened, type RunState } from "./model";

/** Something the host handed the app: a tool result or a re-filled tool input. */
export interface Incoming {
  seq: number;
  opened: Opened;
}

interface Props {
  bridge: Bridge;
  incoming: Incoming | null;
}

/**
 * Lake Query (CAT-242, CAT-296): a SQL editor over query_sql_readonly (DuckDB)
 * or query_sql_datafusion (DataFusion) with a sortable, filterable results
 * table that flips to a chart. The host can pre-fill it (open_lake_query sql) and re-fill it
 * (tool-input notifications); every run publishes model context.
 */
export function Query({ bridge, incoming }: Props) {
  const [sql, setSql] = useState("");
  const [engine, setEngine] = useState<Engine>(DEFAULT_ENGINE);
  const [run, setRun] = useState<RunState>({ state: "idle" });
  const [fullscreen, setFullscreen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const latest = useRef(0); // the run whose answer may still land
  const resultKey = useRef(0); // a fresh Results (sort, filters) per result
  // What outlives a result: the engine that produced it (the toggle may move on),
  // the Table | Chart choice and the last chart settings (CAT-296 review).
  const [ranOn, setRanOn] = useState<Engine>(DEFAULT_ENGINE);
  const [view, setView] = useState<View>("table");
  const lastChart = useRef<ChartConfig | null>(null);
  const engineRef = useRef<Engine>(DEFAULT_ENGINE);
  engineRef.current = engine;
  const textarea = useRef<HTMLTextAreaElement>(null);

  const publish = useCallback(
    (state: RunState, editorSql: string, on: Engine) => {
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(queryContextFor(state, editorSql, on)).catch(() => undefined);
    },
    [bridge],
  );

  useEffect(() => {
    if (!incoming) return;
    latest.current++; // a host re-fill supersedes any run still in flight
    setSql(incoming.opened.sql);
    const { sql: opened, result, error } = incoming.opened;
    const on = incoming.opened.engine ?? engineRef.current;
    setEngine(on);
    if (result) {
      resultKey.current++;
      setRanOn(on);
    }
    const next: RunState = result ? { state: "ready", sql: opened, result } : error ? { state: "error", sql: opened, error } : { state: "idle" };
    setRun(next);
    publish(next, opened, on);
  }, [incoming, publish]);

  // Typing publishes the editor SQL too (debounced), so a host can route a
  // picker click into the editor while the user is mid-query (CAT-242).
  const typed = useRef(false);
  useEffect(() => {
    if (!typed.current) return;
    typed.current = false;
    const t = setTimeout(() => publish(run, sql, engine), TYPING_PUBLISH_MS);
    return () => clearTimeout(t);
  }, [sql, run, engine, publish]);

  const execute = useCallback(async () => {
    const text = sql.trim();
    if (text === "" || run.state === "running") return;
    if (text.length > MAX_SQL_LENGTH) {
      setRun({ state: "error", sql: text, error: `The query is longer than ${MAX_SQL_LENGTH} characters.` });
      return;
    }
    const id = ++latest.current;
    setRun({ state: "running", sql: text });
    const started = performance.now();
    const r = await bridge.callTool<unknown>(engineTool(engine), { sql: text });
    if (latest.current !== id) return; // superseded
    const totalMs = performance.now() - started;
    if (r.ok) {
      resultKey.current++;
      setRanOn(engine);
    }
    const next: RunState = r.ok ? { state: "ready", sql: text, result: { ...queryResultOf(r.value), totalMs } } : { state: "error", sql: text, error: r.error };
    setRun(next);
    publish(next, sql, engine);
  }, [sql, engine, run.state, bridge, publish]);

  const clear = useCallback(() => {
    latest.current++;
    setSql("");
    setRun({ state: "idle" });
    setNotice(null);
    publish({ state: "idle" }, "", engine);
    textarea.current?.focus();
  }, [publish, engine]);

  const changeEngine = useCallback(
    (on: Engine) => {
      setEngine(on);
      publish(run, sql, on);
    },
    [publish, run, sql],
  );

  const sendToChat = useCallback(async () => {
    if (sql.trim() === "") return;
    try {
      await bridge.sendMessage(sendToChatText(sql));
      setNotice("Sent the SQL to the chat.");
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "The host did not accept the message.");
    }
  }, [bridge, sql]);

  const toggleFullscreen = useCallback(async () => {
    const mode = await bridge.requestDisplayMode(fullscreen ? "inline" : "fullscreen").catch(() => (fullscreen ? "fullscreen" : "inline"));
    setFullscreen(mode === "fullscreen");
  }, [bridge, fullscreen]);

  const onKeyDown = (e: KeyboardEvent) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      void execute();
    }
  };

  const running = run.state === "running";
  return (
    <div class={`query ${fullscreen ? "is-fullscreen" : ""}`}>
      <header class="bar">
        <span class="wordmark">Catalyst · Lake Query</span>
        <span class="muted small" style="flex:1">Read-only SQL over the lake</span>
        {bridge.canFullscreen() && (
          <button type="button" class="ghost" onClick={toggleFullscreen} title={fullscreen ? "Exit full screen" : "Full screen"}
            aria-label={fullscreen ? "Exit full screen" : "Full screen"}>
            <Icon name="expand" title={fullscreen ? "Exit full screen" : "Full screen"} />
          </button>
        )}
      </header>
      <section class="editor">
        <textarea ref={textarea} value={sql} spellcheck={false} aria-label="SQL" placeholder="SELECT * FROM catalog.namespace.table LIMIT 100"
          onInput={(e) => { typed.current = true; setSql((e.target as HTMLTextAreaElement).value); }} onKeyDown={onKeyDown} disabled={running} />
        <div class="actions">
          <button type="button" class="ghost" onClick={clear} title="Clear the editor and results (a running query is discarded)">Clear</button>
          <button type="button" class="ghost" onClick={() => void sendToChat()} disabled={sql.trim() === ""} title="Send the SQL to the chat">
            <Icon name="chat" title="Send to chat" /> Send to chat
          </button>
          <span class="hint muted small">Ctrl/Cmd+Enter executes one SELECT</span>
          <EngineToggle engine={engine} disabled={running} onChange={changeEngine} />
          <button type="button" class="primary execute" onClick={() => void execute()} disabled={running || sql.trim() === ""} title="Execute (Ctrl/Cmd+Enter)">
            <Icon name="play" title="Execute" /> {running ? "Executing…" : "Execute"}
          </button>
        </div>
      </section>
      <section class="results">
        {notice && <p class="muted small" role="status">{notice}</p>}
        {run.state === "idle" && <p class="muted">Write a SELECT and execute it. Up to 1,000 rows load; sort, filter and chart them here.</p>}
        {run.state === "running" && <p class="muted" role="status">Running…</p>}
        {run.state === "error" && <p class="error" role="alert">{run.error}</p>}
        {run.state === "ready" && (
          <Results key={resultKey.current} result={run.result} engine={ranOn} view={view} onView={setView}
            initialChart={lastChart.current} onChart={(c) => (lastChart.current = c)} />
        )}
      </section>
    </div>
  );
}
