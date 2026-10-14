import type { AccessLevel, Module, ModuleInfo, Permission } from "@/types/auth";
import { ACCESS_LEVELS } from "./constants";

// Pure view model for the permission matrix: one row per registered module,
// one column per access level (bundle) — see docs/adr/0001-permission-vocabulary.md.
// Kept free of React so it can be snapshot-tested in a node environment.

export interface PermissionMatrixCell {
  level: AccessLevel;
  checked: boolean;
}

export interface PermissionMatrixRow {
  key: Module;
  label: string;
  cells: PermissionMatrixCell[];
}

export interface PermissionMatrixModel {
  columns: AccessLevel[];
  rows: PermissionMatrixRow[];
}

export function getAccess(permissions: Permission[], module: Module): AccessLevel {
  return permissions.find((p) => p.module === module)?.access ?? "none";
}

export function buildPermissionMatrixModel(
  modules: ModuleInfo[],
  permissions: Permission[],
): PermissionMatrixModel {
  return {
    columns: [...ACCESS_LEVELS],
    rows: modules.map((module) => {
      const current = getAccess(permissions, module.key);
      return {
        key: module.key,
        label: module.display_name,
        cells: ACCESS_LEVELS.map((level) => ({ level, checked: current === level })),
      };
    }),
  };
}

// Returns a new permission list with `module` set to `access` ("none" removes
// the grant). Never mutates the input.
export function withAccess(
  permissions: Permission[],
  module: Module,
  access: AccessLevel,
): Permission[] {
  const others = permissions.filter((p) => p.module !== module);
  return access === "none" ? others : [...others, { module, access }];
}
