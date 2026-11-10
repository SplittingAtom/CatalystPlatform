import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { storageOf } from "../src/storage/model";
import { Storage } from "../src/storage/Storage";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const GOLD = "0b6f1c2e-6a1d-4c3b-9f0e-1a2b3c4d5e6f";
const BRONZE = "1b6f1c2e-6a1d-4c3b-9f0e-1a2b3c4d5e6f";
const OLD = "2b6f1c2e-6a1d-4c3b-9f0e-1a2b3c4d5e6f";
const gold = { id: GOLD, name: "Gold lake", bucket_name: "catalyst", endpoint: "http://192.168.1.5:9000", region: "us-east-1", tiers: ["gold", "silver"], priority: 10, warehouse_prefix: "warehouse", status: "active", is_default: true, category: "iceberg", has_custom_credentials: false, description: "Business-ready tables" };
const bronze = { id: BRONZE, name: "Raw", bucket_name: "catalystbronze", endpoint: "http://192.168.1.5:9000", tiers: ["bronze"], priority: 5, status: "active", is_default: false, category: "iceberg", has_custom_credentials: true };
const old = { id: OLD, name: "Old", bucket_name: "legacy", endpoint: "http://10.0.0.9:9000", tiers: [], priority: 1, status: "disabled", is_default: false, has_custom_credentials: false };
const launch = { bucket_count: 2, default_bucket: "catalyst", tier_coverage: { sandbox: false, gold: true, bronze: true, silver: true }, buckets: [gold, bronze], count: 2, include_disabled: false };

/** The table row whose Name cell is `name` (the details pane repeats the name). */
function row(name: string): HTMLElement {
  return within(screen.getByRole("grid")).getByText(name).closest("tr")!;
}

function open(responders = {}, structured: unknown = launch) {
  const fb = fakeBridge(responders);
  render(<Storage bridge={fb.bridge} incoming={{ seq: 1, view: storageOf(structured) }} />);
  return fb;
}

describe("Storage (CAT-248)", () => {
  it("renders the tiles and rows from the launch result and publishes the overview", async () => {
    const { calls, contexts } = open();
    expect(screen.getByText("Catalyst · Storage")).toBeTruthy();
    const tiles = screen.getByLabelText("Storage summary");
    expect(within(tiles).getByText("2")).toBeTruthy();
    expect(within(tiles).getByText("catalyst").tagName).toBe("CODE");
    const badges = within(tiles).getAllByText(/[✓✗]$/).map((b) => [b.textContent, b.className]);
    expect(badges).toEqual([["bronze ✓", "badge covered"], ["silver ✓", "badge covered"], ["gold ✓", "badge covered"], ["sandbox ✗", "badge uncovered"]]);
    expect(screen.getByLabelText("sandbox not covered")).toBeTruthy();
    const rows = within(screen.getByRole("grid")).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.querySelector("td")?.textContent)).toEqual(["Gold lake ★", "Raw"]);
    expect(rows[0]?.querySelector(".status-active")?.textContent).toBe("active");
    expect(screen.getByText(/^updated \d\d:\d\d:\d\d$/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show disabled" }).getAttribute("aria-pressed")).toBe("false");
    expect(calls).toEqual([]);
    await waitFor(() => expect(contexts.length).toBe(1));
    expect(contexts[0]?.text).toBe("Catalyst storage: 2 buckets (default catalyst); tiers covered: bronze, silver, gold; not covered: sandbox.");
    expect(contexts[0]?.structuredContent).toMatchObject({ bucket_count: 2, default_bucket: "catalyst", count: 2, include_disabled: false });
    expect(typeof contexts[0]?.structuredContent.updated_at).toBe("string");
  });

  it("shows the details of a selected bucket and publishes it as context", async () => {
    const { contexts } = open();
    fireEvent.click(row("Raw"));
    expect(row("Raw").className).toContain("selected");
    expect(row("Raw").getAttribute("aria-selected")).toBe("true");
    expect(screen.getByText("custom credentials")).toBeTruthy();
    expect(screen.getAllByText("catalystbronze").length).toBe(2);
    await waitFor(() => expect(contexts.length).toBe(2));
    expect(contexts[1]?.text).toBe("Selected storage bucket Raw (s3 catalystbronze at http://192.168.1.5:9000): tiers bronze, category iceberg, status active, priority 5, default no.");
    expect(contexts[1]?.structuredContent).toMatchObject({ bucket: { id: BRONZE, name: "Raw", has_custom_credentials: true } });
    fireEvent.click(row("Gold lake"));
    expect(screen.getByText("platform credentials")).toBeTruthy();
    expect(screen.getByText("Business-ready tables")).toBeTruthy();
    expect(screen.getByText("us-east-1")).toBeTruthy();
  });

  it("shows disabled buckets through open_storage include_disabled", async () => {
    const { calls, contexts } = open({ open_storage: () => ok({ ...launch, buckets: [gold, bronze, old], count: 3, include_disabled: true }) });
    fireEvent.click(screen.getByRole("button", { name: "Show disabled" }));
    expect(await screen.findByText("Old")).toBeTruthy();
    expect(calls).toEqual([{ name: "open_storage", args: { include_disabled: true } }]);
    expect(row("Old").querySelector(".status-disabled")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show disabled" }).getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(contexts.length).toBe(2));
    expect(contexts[1]?.structuredContent).toMatchObject({ count: 3, include_disabled: true });
  });

  it("keeps the launch result's include_disabled as the toggle's initial state", () => {
    open({}, { ...launch, include_disabled: true });
    expect(screen.getByRole("button", { name: "Show disabled" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("refreshes once with the current toggle state", async () => {
    const { calls, contexts } = open({ open_storage: () => ok({ ...launch, bucket_count: 3 }) });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(contexts.length).toBe(2));
    expect(calls).toEqual([{ name: "open_storage", args: { include_disabled: false } }]);
    expect(contexts[1]?.text).toContain("3 buckets");
  });

  it("shows a failed refresh as an alert and keeps the last good rows", async () => {
    const { contexts } = open({ open_storage: () => fail("Storage status is unavailable (HTTP 503)") });
    fireEvent.click(row("Raw"));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Storage status is unavailable (HTTP 503)");
    expect(row("Gold lake").querySelector(".star")).toBeTruthy();
    expect(row("Raw").getAttribute("aria-selected")).toBe("true");
    expect(contexts.length).toBe(2); // overview + selection, nothing for the failure
  });

  it("shows the empty state and a dash for no default bucket", () => {
    open({}, { bucket_count: 0, tier_coverage: {}, buckets: [], count: 0, include_disabled: false });
    expect(screen.getByText("No buckets.")).toBeTruthy();
    expect(within(screen.getByLabelText("Storage summary")).getAllByText("—").length).toBe(2);
  });
});
