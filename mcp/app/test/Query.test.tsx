import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";

// ECharts needs a real canvas; the wrapper is replaced by a recorder.
const charts = vi.hoisted(() => ({ created: 0, options: [] as any[], disposed: 0 }));
vi.mock("../src/query/echarts", () => ({
  createChart: () => {
    charts.created++;
    return { setOption: (o: unknown) => charts.options.push(o), resize: () => undefined, dispose: () => { charts.disposed++; } };
  },
}));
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
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText("first 2 of 50 rows")).toBeTruthy();
    expect(calls).toEqual([{ name: "query_sql_readonly", args: { sql: "SELECT player_id, hr FROM mlb.lahman.batting" } }]);
    expect(screen.getByText("Server 12 ms")).toBeTruthy();
    expect(screen.getByText(/^Total \d+ ms$/)).toBeTruthy();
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
    expect(await screen.findByText("1 row")).toBeTruthy();
    expect(screen.queryByText(/^Total /)).toBeNull(); // a host pre-run has no round trip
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
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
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
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText("Running…", { selector: "p" })).toBeTruthy();
    fireEvent.click(screen.getByText("Clear"));
    resolve(ok(body));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText("first 2 of 50 rows")).toBeNull();
  });
  it("runs on DataFusion through query_sql_datafusion when the engine is switched", async () => {
    const { bridge, calls, contexts } = fakeBridge({ query_sql_datafusion: () => ok({ ...body, total_count: undefined, truncated: true }) });
    render(<Query bridge={bridge} incoming={null} />);
    fireEvent.click(screen.getByRole("button", { name: "DataFusion" }));
    typeSql("SELECT player_id, hr FROM mlb.lahman.batting");
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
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
    await waitFor(() => expect(screen.getByRole("button", { name: "DataFusion" }).getAttribute("aria-pressed")).toBe("true"));
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    await waitFor(() => expect(calls).toEqual([{ name: "query_sql_datafusion", args: { sql: "SELECT 1" } }]));
  });

  it("a host re-fill without an engine keeps the current one", async () => {
    const { bridge } = fakeBridge({});
    const { rerender } = render(<Query bridge={bridge} incoming={{ seq: 1, opened: { sql: "SELECT 1", engine: "datafusion" } }} />);
    rerender(<Query bridge={bridge} incoming={{ seq: 2, opened: { sql: "SELECT 2" } }} />);
    await waitFor(() => expect((screen.getByLabelText("SQL") as HTMLTextAreaElement).value).toBe("SELECT 2"));
    expect(screen.getByRole("button", { name: "DataFusion" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "DuckDB" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("puts Execute at the right end of the editor bar, after the engine toggle", () => {
    const { bridge } = fakeBridge({});
    render(<Query bridge={bridge} incoming={null} />);
    const execute = screen.getByTitle("Execute (Ctrl/Cmd+Enter)");
    expect(execute.textContent).toContain("Execute");
    const bar = execute.parentElement as HTMLElement;
    expect(bar.lastElementChild).toBe(execute);
    const group = screen.getByRole("group", { name: "Engine" });
    expect(group.compareDocumentPosition(execute) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("button", { name: "DuckDB" }).className).toContain("duckdb");
    expect(screen.getByRole("button", { name: "DataFusion" }).className).toContain("datafusion");
  });

  const wide = { schema: [{ name: "team", type: "string" }, { name: "hr", type: "long" }], data: { team: ["NYA", "BOS", "LAN"], hr: [30, 45, 12] }, row_count: 3, execution_time_ms: 5 };
  const cells = (col: number) => screen.getAllByRole("row").slice(2).map((r) => r.querySelectorAll("td")[col]?.textContent);

  it("sorts by a column header click and filters per column", async () => {
    const { bridge } = fakeBridge({ query_sql_readonly: () => ok(wide) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT team, hr FROM t");
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    expect(await screen.findByText("3 rows")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Sort by hr/ }));
    expect(cells(1)).toEqual(["12", "30", "45"]);
    fireEvent.click(screen.getByRole("button", { name: /Sort by hr/ }));
    expect(cells(1)).toEqual(["45", "30", "12"]);
    fireEvent.input(screen.getByLabelText("Filter hr"), { target: { value: ">=30" } });
    await waitFor(() => expect(cells(0)).toEqual(["BOS", "NYA"])); // filters apply after a short debounce
    expect(screen.getByText("2 shown · 3 rows")).toBeTruthy();
    fireEvent.input(screen.getByLabelText("Filter team"), { target: { value: "zzz" } });
    expect(await screen.findByText("No rows match the filters.")).toBeTruthy();
  });

  it("flips to a full-width chart and keeps the chart tools in a dropdown panel", async () => {
    charts.created = 0;
    charts.options.length = 0;
    const { bridge } = fakeBridge({ query_sql_readonly: () => ok(wide) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT team, hr FROM t");
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    await screen.findByText("3 rows");
    expect(screen.getByRole("button", { name: "Table" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Chart" }));
    await waitFor(() => expect(charts.created).toBe(1));
    const first = charts.options.at(-1);
    expect(first.series[0]).toMatchObject({ type: "bar", name: "hr", data: [30, 45, 12] });
    expect(screen.queryByRole("region", { name: "Chart options" })).toBeNull(); // closed: the chart has the full width
    fireEvent.click(screen.getByRole("button", { name: /Chart options/ }));
    const panel = screen.getByRole("region", { name: "Chart options" });
    fireEvent.click(within(panel).getByRole("button", { name: "Pie" }));
    await waitFor(() => expect(charts.options.at(-1).series[0].type).toBe("pie"));
    // the chart draws what the table shows: filters carry over
    fireEvent.click(screen.getByRole("button", { name: "Table" }));
    fireEvent.input(screen.getByLabelText("Filter team"), { target: { value: "NYA" } });
    await screen.findByText("1 shown · 3 rows");
    fireEvent.click(screen.getByRole("button", { name: "Chart" }));
    await waitFor(() => expect(charts.options.at(-1).series[0].data).toEqual([{ name: "NYA", value: 30 }]));
  });

  it("labels a result with the engine that ran it, not the toggle's current position", async () => {
    const { bridge } = fakeBridge({ query_sql_readonly: () => ok(wide) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT team, hr FROM t");
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    await screen.findByText("3 rows");
    fireEvent.click(screen.getByRole("button", { name: "DataFusion" }));
    const badge = document.querySelector(".engine-badge") as HTMLElement;
    expect(badge.textContent).toContain("DuckDB");
  });

  it("stays in the chart view when the query is executed again", async () => {
    const { bridge } = fakeBridge({ query_sql_readonly: () => ok(wide) });
    render(<Query bridge={bridge} incoming={null} />);
    typeSql("SELECT team, hr FROM t");
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    await screen.findByText("3 rows");
    fireEvent.click(screen.getByRole("button", { name: "Chart" }));
    fireEvent.click(screen.getByTitle("Execute (Ctrl/Cmd+Enter)"));
    await screen.findByText("3 rows");
    expect(screen.getByRole("button", { name: "Chart" }).getAttribute("aria-pressed")).toBe("true");
  });
});
