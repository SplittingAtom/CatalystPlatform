import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { executeSqlViaRust, RUST_BUSY_MAX_ATTEMPTS } from "@/lib/api";

// CAT-259: a saturated DataFusion pod answers 429 + Retry-After; the client
// retries a bounded number of times and then reports a clear busy message.

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}

const okBody = { schema: [{ name: "x", type: "int64" }], data: { x: [1] }, row_count: 1, execution_time_ms: 3 };

describe("executeSqlViaRust busy handling", () => {
  const sleep = vi.fn(async () => {});
  beforeEach(() => sleep.mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("retries a 429 and succeeds, honouring Retry-After", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(429, { error: "busy" }, { "Retry-After": "2" }))
      .mockResolvedValueOnce(jsonResponse(200, okBody));
    vi.stubGlobal("fetch", fetchMock);
    const onBusyRetry = vi.fn();
    const res = await executeSqlViaRust("SELECT 1", { onBusyRetry, sleep });
    expect(res.data?.row_count).toBe(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onBusyRetry).toHaveBeenCalledWith(1, 2000);
    expect(sleep).toHaveBeenCalledWith(2000);
  });

  it("gives up after the max attempts with the server's busy message", async () => {
    const fetchMock = vi.fn().mockImplementation(async () =>
      jsonResponse(429, { error: "DataFusion engine is busy; retry in 1s" }, { "Retry-After": "1" }));
    vi.stubGlobal("fetch", fetchMock);
    const res = await executeSqlViaRust("SELECT 1", { sleep });
    expect(fetchMock).toHaveBeenCalledTimes(RUST_BUSY_MAX_ATTEMPTS);
    expect(res.error).toBe("DataFusion engine is busy; retry in 1s");
  });

  it("clamps silly Retry-After values and does not retry other errors", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(429, {}, { "Retry-After": "3600" }))
      .mockResolvedValueOnce(jsonResponse(500, { error: "Query execution failed" }));
    vi.stubGlobal("fetch", fetchMock);
    const res = await executeSqlViaRust("SELECT 1", { sleep });
    expect(sleep).toHaveBeenCalledWith(5000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(res.error).toBe("Query execution failed");
  });
});
