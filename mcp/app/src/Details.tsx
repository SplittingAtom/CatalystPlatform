import { Icon } from "./icons";
import { Grid } from "./Grid";
import { identifier, useInChatText, type Column, type Preview, type Selection } from "./model";

type Loaded<T> = { state: "loading" } | { state: "error"; error: string } | ({ state: "ready" } & T);

export interface DetailState {
  sel: Selection;
  columns: Loaded<{ items: Column[] }>;
  preview: Loaded<{ value: Preview }>;
}

export function Details({ state, onUseInChat }: { state: DetailState; onUseInChat: (text: string) => void }) {
  const { sel } = state;
  return (
    <div class="detail">
      <div class="detail-head">
        <Icon name={sel.kind === "view" ? "view" : "table"} title={sel.kind === "view" ? "View" : "Table"} />
        <code class="ident">{identifier(sel)}</code>
        <button type="button" class="primary" onClick={() => onUseInChat(useInChatText(sel))} title="Insert into the chat">
          <Icon name="chat" title="Use in chat" /> Use in chat
        </button>
      </div>

      <h3>Schema</h3>
      {state.columns.state === "loading" && <p class="muted">Loading schema…</p>}
      {state.columns.state === "error" && <p class="error">{state.columns.error}</p>}
      {state.columns.state === "ready" && (
        <table class="schema">
          <thead>
            <tr><th>Column</th><th>Type</th><th>Nullable</th></tr>
          </thead>
          <tbody>
            {state.columns.items.map((c) => (
              <tr key={c.name} title={c.doc ?? ""}>
                <td>{c.name}</td>
                <td><code>{c.type}</code></td>
                <td>{c.nullable ? "yes" : "no"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3>Sample rows</h3>
      {state.preview.state === "loading" && <p class="muted">Loading rows…</p>}
      {state.preview.state === "error" && <p class="error">{state.preview.error}</p>}
      {state.preview.state === "ready" && <Grid result={state.preview.value} />}
    </div>
  );
}
