import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { Query } from "../src/query/Query";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const body = { schema: [{ name: "player_id", type: "string" }, { name: "hr", type: "long" }], data: { player_id: ["a", "b"], hr: [1, null] }, row_count: 2, total_count: 50, execution_time_ms: 12.4 };

function typeSql(text: string) {
  fireEvent.input(screen.getByLabelText("SQL"), { target: { value: text } });
}

describe("Query", () => {
  it("runs the SQL unmodified through query_sql_readonly and shows the grid with the total", async () => {
    const { bridge, calls, contexts } = fakeBridge({ query_sql_readonly: () => ok(body) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT player_id, hr FROM mlb.lahman.batting");
    fireEvent.click(screen.getByTitle("Run (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText("first 2 of 50 rows")).toBeTruthy();
    expect(calls).toEqual([{ name: "query_sql_readonly", args: { sql: "SELECT player_id, hr FROM mlb.lahman.batting" } }]);
    expect(screen.getByText("12 ms")).toBeTruthy();
    expect(contexts.length).toBe(1);
    expect(contexts[0]?.structuredContent).toMatchObject({ sql: "SELECT player_id, hr FROM mlb.lahman.batting", status: "ready", total: 50 });
    expect(contexts[0]?.text).toContain("shows 2 of 50 rows");
  });

  it("runs on Ctrl+Enter and shows the tool's error text", async () => {
    const { bridge, contexts } = fakeBridge({ query_sql_readonly: () => fail("Only one read-only SELECT is allowed (HTTP 400)") });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("DROP TABLE x");
    fireEvent.keyDown(screen.getByLabelText("SQL"), { key: "Enter", ctrlKey: true });
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Only one read-only SELECT");
    await waitFor(() => expect(contexts[0]?.text).toContain("failed to run"));
  });

  it("takes a pre-filled, pre-run query from the host and a later tool-input re-fill", async () => {
    const { bridge, calls, contexts } = fakeBridge({});
    const { rerender } = render(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "SELECT 1", result: { schema: [{ name: "one", type: "int" }], data: { one: [1] }, row_count: 1 } } }} />);
    expect(await screen.findByText("1 rows shown")).toBeTruthy();
    expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("SELECT 1");
    rerender(<Query bridge={bridge} incoming={{ seq: 2, opened: { sql: "SELECT 1 FROM `mlb.lahman.batting`" } }} />);
    await waitFor(() => expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("SELECT 1 FROM `mlb.lahman.batting`"));
    expect(calls).toEqual([]); // the host's inputs are shown, never re-run on their own
    expect(contexts.length).toBe(2);
    expect(contexts[1]?.text).toContain("not run yet");
  });

  it("shows a failed pre-run's SQL and error from the host", async () => {
    const { bridge, contexts } = fakeBridge({});
    render(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "DROP TABLE x", error: "Only SELECT queries are allowed (got DROP)" } }} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Only SELECT");
    expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("DROP TABLE x");
    await waitFor(() => expect(contexts[0]?.structuredContent).toMatchObject({ sql: "DROP TABLE x", status: "error" }));
  });

  it("lets a host re-fill supersede a run still in flight", async () => {
    let resolve: (v: ReturnType<typeof ok>) => void = () => undefined;
    const { bridge, contexts } = fakeBridge({ query_sql_readonly: () => new Promise((r) => (resolve = r)) });
    const { rerender } = render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT 3");
    fireEvent.click(screen.getByTitle("Run (Ctrl/Cmd+Enter)"));
    rerender(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "SELECT 4" } }} />);
    resolve(ok(body));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText("first 2 of 50 rows")).toBeNull();
    expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("SELECT 4");
    expect(contexts.length).toBe(1);
    expect(contexts[0]?.structuredContent).toMatchObject({ sql: "SELECT 4", status: "idle" });
  });

  it("publishes the editor SQL while typing (debounced) so a host can route into it", async () => {
    const { bridge, contexts } = fakeBridge({});
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT player_id");
    typeSql("SELECT player_id, hr FROM");
    expect(contexts.length).toBe(0);
    await waitFor(() => expect(contexts.length).toBe(1), { timeout: 2000 });
    expect(contexts[0]?.structuredContent).toMatchObject({ sql: "SELECT player_id, hr FROM", status: "idle" });
  });

  it("sends the SQL to the chat as a fenced block", async () => {
    const { bridge, messages } = fakeBridge({});
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT 2");
    fireEvent.click(screen.getByRole("button", { name: /Send to chat/ }));
    await waitFor(() => expect(messages).toEqual(["```sql\nSELECT 2\n```"]));
  });

  it("ignores a stale answer after Clear", async () => {
    let resolve: (v: ReturnType<typeof ok>) => void = () => undefined;
    const { bridge } = fakeBridge({ query_sql_readonly: () => new Promise((r) => (resolve = r)) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT 3");
    fireEvent.click(screen.getByTitle("Run (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText("Running…", { selector: "p" })).toBeTruthy();
    fireEvent.click(screen.getByText("Clear"));
    resolve(ok(body));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText("first 2 of 50 rows")).toBeNull();
  });
  it("runs on DataFusion through query_sql_datafusion when the engine is switched", async () => {
    const { bridge, calls, contexts } = fakeBridge({ query_sql_datafusion: () => ok({ ...body, total_count: undefined, truncated: true }) });
    render(<Query bridge={bridge} incoming={null} />);
    fireEvent.change(screen.getByLabelText("Engine"), { target: { value: "datafusion" } });
    typeSql("SELECT player_id, hr FROM mlb.lahman.batting");
    fireEvent.click(screen.getByTitle("Run (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText(/More rows matched/)).toBeTruthy();
    expect(calls).toEqual([{ name: "query_sql_datafusion", args: { sql: "SELECT player_id, hr FROM mlb.lahman.batting" } }]);
    const ready = contexts.find((c) => c.structuredContent.status === "ready");
    expect(ready?.structuredContent).toMatchObject({ engine: "datafusion", status: "ready" });
    expect(ready?.text).toContain("on DataFusion");
    expect(ready?.text).toContain("row cap");
  });

  it("keeps the engine the host opened with for later runs", async () => {
    const { bridge, calls } = fakeBridge({ query_sql_datafusion: () => ok(body) });
    render(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "SELECT 1", engine: "datafusion" } }} />);
    await waitFor(() => expect((screen.getByLabelText("Engine") as HTMLSelectElement).value).toBe("datafusion"));
    fireEvent.click(screen.getByTitle("Run (Ctrl/Cmd+Enter)"));
    await waitFor(() => expect(calls).toEqual([{ name: "query_sql_datafusion", args: { sql: "SELECT 1" } }]));
  });

  it("a host re-fill without an engine keeps the current one", async () => {
    const { bridge } = fakeBridge({});
    const { rerender } = render(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "SELECT 1", engine: "datafusion" } }} />);
    rerender(<Query bridge={bridge} incoming={{ seq: 2, opened: { sql: "SELECT 2" } }} />);
    await waitFor(() => expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("SELECT 2"));
    expect((screen.getByLabelText("Engine") as HTMLSelectElement).value).toBe("datafusion");
  });
});
