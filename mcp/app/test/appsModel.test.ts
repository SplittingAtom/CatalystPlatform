import { describe, expect, it } from "vitest";
import { iconsOf, monogram, openable, openedOf, statusNote } from "../src/foundry/apps/model";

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
