import { describe, expect, it } from "vitest";
import { hasAccess, type Permission } from "@/types/auth";
import { ACCESS_LEVELS, FALLBACK_MODULES } from "../constants";
import { buildPermissionMatrixModel, getAccess, withAccess } from "../permission-matrix-model";

// CAT-195 / ADR 0001: the permission matrix gains the `admin` level (a bundle
// above contributor). Snapshot against the seeded module list the matrix
// falls back to; per-action grant rows are out of scope.

const SAMPLE: Permission[] = [
  { module: "catalog", access: "admin" },
  { module: "query", access: "contributor" },
  { module: "logs", access: "reader" },
];

describe("permission matrix access levels", () => {
  it("orders the columns none < reader < contributor < admin", () => {
    expect(ACCESS_LEVELS).toEqual(["none", "reader", "contributor", "admin"]);
  });
});

describe("buildPermissionMatrixModel", () => {
  it("has one row per seeded module, in registry order", () => {
    const model = buildPermissionMatrixModel(FALLBACK_MODULES, []);
    expect(FALLBACK_MODULES).toHaveLength(10);
    expect(model.rows.map((r) => r.key)).toEqual(FALLBACK_MODULES.map((m) => m.key));
  });

  it("checks exactly one level per row", () => {
    const model = buildPermissionMatrixModel(FALLBACK_MODULES, SAMPLE);
    for (const row of model.rows) {
      expect(row.cells.filter((c) => c.checked)).toHaveLength(1);
    }
  });

  it("renders an admin grant in the admin column", () => {
    const model = buildPermissionMatrixModel(FALLBACK_MODULES, SAMPLE);
    const catalog = model.rows.find((r) => r.key === "catalog");
    expect(catalog?.cells.find((c) => c.checked)?.level).toBe("admin");
  });

  it("matches the seeded-module snapshot", () => {
    expect(buildPermissionMatrixModel(FALLBACK_MODULES, SAMPLE)).toMatchSnapshot();
  });
});

describe("withAccess", () => {
  it("sets admin without mutating the input", () => {
    const before = [...SAMPLE];
    const next = withAccess(SAMPLE, "query", "admin");
    expect(SAMPLE).toEqual(before);
    expect(getAccess(next, "query")).toBe("admin");
  });

  it("removes the grant for none", () => {
    expect(getAccess(withAccess(SAMPLE, "catalog", "none"), "catalog")).toBe("none");
    expect(withAccess(SAMPLE, "catalog", "none")).toHaveLength(2);
  });
});

describe("hasAccess with the admin level", () => {
  const perms = { catalog: "admin", query: "contributor" } as const;

  it("admin satisfies every lower level", () => {
    for (const level of ["none", "reader", "contributor", "admin"] as const) {
      expect(hasAccess(perms, "catalog", level)).toBe(true);
    }
  });

  it("contributor does not satisfy admin", () => {
    expect(hasAccess(perms, "query", "admin")).toBe(false);
    expect(hasAccess(perms, "query", "contributor")).toBe(true);
  });

  it("an unknown level from the wire fails closed", () => {
    const wire = { catalog: "superuser" } as unknown as Record<string, "none">;
    expect(hasAccess(wire, "catalog", "reader")).toBe(false);
  });
});
