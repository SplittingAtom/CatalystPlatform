import { beforeEach, expect, test, vi } from "vitest";
import { getRuntimeTransfer, transferRuntime } from "../api";
import { transferApplication } from "../transfer";

vi.mock("../api", () => ({ transferRuntime: vi.fn(), getRuntimeTransfer: vi.fn() }));

const at = (status: string, over = {}) => ({
  transfer_id: "t1", status, done: status !== "running", owner_name: "Mo", reason: null,
  next: null, ...over,
});
const start = vi.mocked(transferRuntime);
const poll = vi.mocked(getRuntimeTransfer);
const go = () => transferApplication("a1", "mo@example.com", async () => {});

beforeEach(() => { start.mockReset(); poll.mockReset(); });

test("is followed to its end, through a missed answer", async () => {
  start.mockResolvedValue(at("running") as never);
  poll.mockResolvedValueOnce(at("running") as never)
    .mockRejectedValueOnce(new Error("502"))
    .mockResolvedValueOnce(at("succeeded") as never);
  expect((await go()).status).toBe("succeeded");
  expect(poll).toHaveBeenCalledWith("a1", "t1");
});

test("a failure is reported with the server's reason, never as transferred", async () => {
  start.mockResolvedValue(at("running") as never);
  poll.mockResolvedValue(at("failed", { reason: "its container did not stop" }) as never);
  await expect(go()).rejects.toThrow("its container did not stop");
});

test("a wait without answers ends, and does not claim either outcome", async () => {
  start.mockResolvedValue(at("running") as never);
  poll.mockRejectedValue(new Error("502"));
  await expect(go()).rejects.toThrow("could not be read");
});
