import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { DeployEntries } from "@/components/deployments/deploy-entries";
import type { DeployAttempt, DeploymentRow } from "../api";
import {
  accessChoices, applicationDeploys, filterRows, healthOf, lossOf, modelDeploys, resourcesLabel, rollbackTarget,
  unknownPrivate, useLabel,
} from "../deployments";

const row = (over: Partial<DeploymentRow> = {}): DeploymentRow => ({
  kind: "application", id: "a1", runtime_id: "a1", name: "Sales", workspace: "acme", project: "web",
  status: "ready", status_message: "", access: "private", owner_id: "u1", owner_name: "Ann",
  mine: true, locked: false, cpus: 1, memory_mb: 1536, storage_gb: 5, commit: "abc1234",
  version: null, created_at: "2026-10-01T00:00:00Z", last_deploy: null,
  use: { state: "unused", days: 30, last_used_at: null, known_since: "2026-10-01T00:00:00Z" },
  role: "owner", actions: ["view"], calls: [], ...over,
});
const use = (state: "active" | "unused" | "unknown", last: string | null = null, since: string | null = null) =>
  ({ state, days: 30, last_used_at: last, known_since: since });

describe("clean-up filter", () => {
  const unused = row();
  const unknown = row({ id: "a2", use: use("unknown") });
  const shared = row({ id: "a3", access: "workspace" });
  const active = row({ id: "a4", use: use("active", "2026-12-01T00:00:00Z") });
  const all = [unused, unknown, shared, active];

  test("holds private deployments known to be unused, and nothing unknown or shared", () => {
    expect(filterRows(all, { kind: "all", query: "", unusedPrivate: true })).toEqual([unused]);
    expect(unknownPrivate(all)).toBe(1);
  });
  test("an unknown use is said to be unknown", () => {
    expect(useLabel(unknown)).toBe("Unknown (not recorded)");
    expect(useLabel(row({ use: use("unknown", null, "2026-12-20T10:00:00Z") })))
      .toBe("Unknown (recorded since 2026-12-20)");
    expect(useLabel(unused)).toBe("Unused for 30 days");
  });
  test("search and type", () => {
    const model = row({ kind: "model", id: "m1", name: "Churn", slug: "churn" });
    expect(filterRows([unused, model], { kind: "model", query: "", unusedPrivate: false })).toEqual([model]);
    expect(filterRows([unused, model], { kind: "all", query: " CHURN ", unusedPrivate: false })).toEqual([model]);
  });
});

test("a deletion says what is lost, and which applications call the model", () => {
  const model = row({ kind: "model", id: "m1", name: "Churn", slug: "churn" });
  const app = row({ calls: [{ deployment_id: "m1", workspace: "acme", project: "web", slug: "churn",
    name: "Churn", last_called_at: "2026-12-01T00:00:00Z" }] });
  expect(lossOf(app, [app, model])).toMatch(/uncommitted changes.*deleted for good/);
  expect(lossOf(model, [app, model])).toMatch(/keys stop working.*versions are kept.*Sales/);
});

test("health, resources and access choices", () => {
  expect(healthOf(row()).label).toBe("Running");
  expect(healthOf(row({ status_message: "Degraded: 4 restarts" })).label).toBe("Degraded");
  expect(healthOf(row({ kind: "model", status: "healthy" })).label).toBe("Healthy");
  expect(resourcesLabel(row())).toBe("1 vCPU · 1.5 GiB · 5 GiB disk");
  expect(accessChoices(row({ kind: "model", access: "public" }))).toEqual([]);
});

describe("deploys", () => {
  const attempt = {
    deploy_id: "d1", kind: "deploy", status: "succeeded", commit_sha: "def5678", reason: null,
    created_at: "2026-12-01T00:00:00Z", requested_by_name: "Ann", client: "Kaiju",
    agent: "builder", conversation: "conv-1", connection: "api_key",
  } as unknown as DeployAttempt;

  test("name commit, person and client, and label the caller's claims as reported", () => {
    const entries = applicationDeploys({
      deploys: [{ sha: "def5678", ref: "main", at: "t" }, { sha: "abc1234", ref: "main", at: "t", note: "provision" }],
      attempts: [attempt], created: null,
    }, "2026-11-01T00:00:00Z");
    expect(entries.map((e) => [e.what, e.commit])).toEqual([["Deployed", "def5678"], ["Created", "abc1234"]]);
    const html = renderToStaticMarkup(<DeployEntries entries={entries} />);
    expect(html).toContain("by Ann");
    expect(html).toContain("(API key)");
    expect(html).toContain("Reported by the caller: client Kaiju · agent builder · conversation conv-1");
    // The creation predates the record: say so instead of guessing the person.
    expect(html).toContain("by not recorded");
  });
  test("a rollback goes to the last commit that did not fail to start", () => {
    const rec = (sha: string) => ({ sha, ref: "main", at: "t" });
    const deploys = [rec("ccc"), rec("bbb"), rec("aaa")];
    const failed = { ...attempt, commit_sha: "bbb", status: "failed" as const };
    expect(rollbackTarget({ deploys, attempts: [failed] })).toBe("aaa");
    expect(rollbackTarget({ deploys, attempts: [failed, { ...failed, status: "succeeded" }] })).toBe("bbb");
    expect(rollbackTarget({ deploys: [rec("ccc"), rec("ccc")] })).toBeNull();
    expect(rollbackTarget({ deploys: [] })).toBeNull();
  });
  test("a caller's text is shown as text", () => {
    const [entry] = modelDeploys([{ action: "promote", status: "succeeded", version: 2,
      started_at: "2026-12-01T00:00:00Z", actor_name: "Ann", commit: "abc", client: "<img src=x>" }]);
    const html = renderToStaticMarkup(<DeployEntries entries={[entry]} />);
    expect(html).toContain("Promoted");
    expect(html).not.toContain("<img");
  });
});
