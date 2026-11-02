import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "../bridge";
import { Grid } from "../Grid";
import { Icon } from "../icons";
import { TOOLS } from "../model";
import { MAX_SQL_LENGTH, TYPING_PUBLISH_MS, queryContextFor, queryResultOf, sendToChatText, type Opened, type RunState } from "./model";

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
 * Lake Query (CAT-242): a SQL editor over query_sql_readonly with a results
 * grid. The host can pre-fill it (open_lake_query sql) and re-fill it
 * (tool-input notifications); every run publishes model context.
 */
export function Query({ bridge, incoming }: Props) {
  const [sql, setSql] = useState("");
  const [run, setRun] = useState<RunState>({ state: "idle" });
  const [fullscreen, setFullscreen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const latest = useRef(0); // the run whose answer may still land
  const textarea = useRef<HTMLTextAreaElement>(null);

  const publish = useCallback(
    (state: RunState, editorSql: string) => {
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(queryContextFor(state, editorSql)).catch(() => undefined);
    },
    [bridge],
  );

  useEffect(() => {
    if (!incoming) return;
    latest.current++; // a host re-fill supersedes any run still in flight
    setSql(incoming.opened.sql);
    const { sql: opened, result, error } = incoming.opened;
    const next: RunState = result ? { state: "ready", sql: opened, result } : error ? { state: "error", sql: opened, error } : { state: "idle" };
    setRun(next);
    publish(next, opened);
  }, [incoming, publish]);

  // Typing publishes the editor SQL too (debounced), so a host can route a
  // picker click into the editor while the user is mid-query (CAT-242).
  const typed = useRef(false);
  useEffect(() => {
    if (!typed.current) return;
    typed.current = false;
    const t = setTimeout(() => publish(run, sql), TYPING_PUBLISH_MS);
    return () => clearTimeout(t);
  }, [sql, run, publish]);

  const execute = useCallback(async () => {
    const text = sql.trim();
    if (text === "" || run.state === "running") return;
    if (text.length > MAX_SQL_LENGTH) {
      setRun({ state: "error", sql: text, error: `The query is longer than ${MAX_SQL_LENGTH} characters.` });
      return;
    }
    const id = ++latest.current;
    setRun({ state: "running", sql: text });
    const r = await bridge.callTool<unknown>(TOOLS.query, { sql: text });
    if (latest.current !== id) return; // superseded
    const next: RunState = r.ok ? { state: "ready", sql: text, result: queryResultOf(r.value) } : { state: "error", sql: text, error: r.error };
    setRun(next);
    publish(next, sql);
  }, [sql, run.state, bridge, publish]);

  const clear = useCallback(() => {
    latest.current++;
    setSql("");
    setRun({ state: "idle" });
    setNotice(null);
    publish({ state: "idle" }, "");
    textarea.current?.focus();
  }, [publish]);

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
          <button type="button" class="primary" onClick={() => void execute()} disabled={running || sql.trim() === ""} title="Run (Ctrl/Cmd+Enter)">
            <Icon name="play" title="Run" /> {running ? "Running…" : "Run"}
          </button>
          <button type="button" class="ghost" onClick={clear} title="Clear the editor and results (a running query is discarded)">Clear</button>
          <button type="button" class="ghost" onClick={() => void sendToChat()} disabled={sql.trim() === ""} title="Send the SQL to the chat">
            <Icon name="chat" title="Send to chat" /> Send to chat
          </button>
          <span class="hint muted small">Ctrl/Cmd+Enter runs one SELECT</span>
        </div>
      </section>
      <section class="results" aria-live="polite">
        {notice && <p class="muted small" role="status">{notice}</p>}
        {run.state === "idle" && <p class="muted">Write a SELECT and run it. Results show the first 200 rows.</p>}
        {run.state === "running" && <p class="muted">Running…</p>}
        {run.state === "error" && <p class="error" role="alert">{run.error}</p>}
        {run.state === "ready" && (
          <>
            <p class="meta muted small">
              <span>{run.result.schema.length} columns</span>
              {run.result.elapsedMs !== undefined && <span>{Math.round(run.result.elapsedMs)} ms</span>}
            </p>
            <Grid result={run.result} total={run.result.total} />
          </>
        )}
      </section>
    </div>
  );
}
