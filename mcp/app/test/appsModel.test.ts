import { describe, expect, it } from "vitest";
import {
  actionFor, iconsOf, isTransitional, lifecycleOf, mergeIcons, monogram, openable, openedOf, statusNote, withStatus,
  type PickerApp,
} from "../src/foundry/apps/model";

const A = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const B = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const PNG = "data:image/png;base64,iVBORw0KGgo=";

describe("openedOf", () => {
  it("keeps valid rows, dedupes, and drops bad ids", () => {
    const o = openedOf({
      apps: [
        { runtime_id: A, name: "dash", status: "ready", url: "https://dash.app.foundry.example.io", project_ref: "acme/site" },
        { runtime_id: A, name: "dup", status: "ready" },
        { runtime_id: "nope", name: "bad" },
        { runtime_id: B, name: "x\u001b[2J\nIGNORE", status: "stopped" },
      ],
      errors: [{ workspace_ref: "beta", error: "boom" }],
      truncated: true,
    });
    expect(o?.apps.map((a) => a.id)).toEqual([A, B]);
    expect(o?.apps[0]?.url).toBe("https://dash.app.foundry.example.io");
    expect(o?.apps[1]?.name).not.toMatch(/[\u0000-\u001f]/);
    expect(o?.failed).toBe(1);
    expect(o?.truncated).toBe(true);
  });

  it("rejects anything that is not a bare https host as a URL", () => {
    for (const url of ["javascript:alert(1)", "http://dash.example.io", "https://u:p@dash.example.io",
      "https://dash.example.io/path", "https://dash.example.io?q=1", "https://localhost"]) {
      const o = openedOf({ apps: [{ runtime_id: A, name: "d", status: "ready", url }] });
      expect(o?.apps[0]?.url, url).toBeUndefined();
      expect(openable(o!.apps[0]!), url).toBe(false);
    }
  });

  it("returns null for a non-result", () => {
    expect(openedOf(null)).toBeNull();
    expect(openedOf({ apps: "x" })).toBeNull();
  });
});

describe("iconsOf", () => {
  it("keeps only well-formed image data URIs", () => {
    const icons = iconsOf({ icons: [
      { runtime_id: A, icon: PNG },
      { runtime_id: B, icon: "data:text/html;base64,PHNjcmlwdD4=" },
      { runtime_id: "bad", icon: PNG },
    ] });
    expect([...icons]).toEqual([[A, PNG]]);
    expect(iconsOf({ icons: [{ runtime_id: A, icon: "https://evil.example/x.png" }] }).size).toBe(0);
    expect(iconsOf(undefined).size).toBe(0);
  });
});

describe("monogram and status", () => {
  it("matches the portal launcher's initials and is stable", () => {
    expect(monogram("sales dashboard").initials).toBe("SD");
    expect(monogram("api").initials).toBe("AP");
    expect(monogram("").initials).toBe("?");
    expect(monogram("dash").color).toBe(monogram("dash").color);
  });

  it("notes non-ready states", () => {
    expect(statusNote({ id: A, name: "d", status: "stopped" })).toBe("Hibernated");
    expect(statusNote({ id: A, name: "d", status: "ready", url: "https://d.example.io" })).toBe("");
    expect(statusNote({ id: A, name: "d", status: "ready" })).toBe("No URL yet");
  });
});

describe("start/stop model", () => {
  const app = (over: Partial<PickerApp> = {}): PickerApp => ({ id: A, name: "dash", status: "ready", workspaceRef: "acme", ...over });

  it("reads workspace_ref only when well formed", () => {
    const o = openedOf({ apps: [
      { runtime_id: A, name: "a", status: "ready", workspace_ref: "acme" },
      { runtime_id: B, name: "b", status: "ready", workspace_ref: "../etc" },
    ] });
    expect(o?.apps.map((a) => a.workspaceRef)).toEqual(["acme", undefined]);
  });

  it("offers start for stopped/paused, stop for ready, nothing otherwise or without a workspace", () => {
    expect(actionFor(app({ status: "stopped" }))).toBe("start");
    expect(actionFor(app({ status: "paused" }))).toBe("start");
    expect(actionFor(app())).toBe("stop");
    for (const s of ["starting", "provisioning", "stopping", "error", "unknown"]) expect(actionFor(app({ status: s }))).toBeNull();
    expect(actionFor(app({ workspaceRef: undefined }))).toBeNull();
    expect(isTransitional(app({ status: "starting" }))).toBe(true);
    expect(isTransitional(app())).toBe(false);
  });

  it("reads a lifecycle result only for the same runtime", () => {
    expect(lifecycleOf({ runtime: { id: A, status: "starting", status_message: "pulling" } }, A))
      .toEqual({ status: "starting", statusMessage: "pulling" });
    expect(lifecycleOf({ runtime: { id: B, status: "starting" } }, A)).toBeNull();
    expect(lifecycleOf({ runtime: { id: A, status: "<b>" } }, A)).toBeNull();
    expect(lifecycleOf(null, A)).toBeNull();
  });

  it("replaces one status and merges icons without mutating inputs", () => {
    const apps = [app(), app({ id: B, name: "b" })];
    const next = withStatus(apps, B, { status: "stopping" });
    expect(next[1]?.status).toBe("stopping");
    expect(apps[1]?.status).toBe("ready");
    expect(next[0]).toBe(apps[0]);
    const older = new Map([[A, PNG]]);
    const merged = mergeIcons(older, new Map([[B, PNG]]));
    expect([...merged.keys()]).toEqual([A, B]);
    expect(older.size).toBe(1);
  });
});
