"use client";

import { useEffect, useState } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { listModules } from "@/lib/api";
import type { Permission, Module, AccessLevel, ModuleInfo } from "@/types/auth";
import { FALLBACK_MODULES } from "./constants";
import { buildPermissionMatrixModel, withAccess } from "./permission-matrix-model";

interface PermissionMatrixProps {
  permissions: Permission[];
  onChange: (permissions: Permission[]) => void;
  disabled?: boolean;
}

export function PermissionMatrix({
  permissions,
  onChange,
  disabled = false,
}: PermissionMatrixProps) {
  // Module list comes from the backend registry; the static fallback keeps
  // the matrix usable while loading or if the request fails.
  const [modules, setModules] = useState<ModuleInfo[]>(FALLBACK_MODULES);

  useEffect(() => {
    let cancelled = false;
    listModules()
      .then((result) => {
        if (!cancelled && result.data?.modules?.length) {
          setModules(result.data.modules);
        }
      })
      .catch(() => {
        // Keep the fallback list; the registry endpoint may be unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const setAccess = (module: Module, access: AccessLevel) => {
    onChange(withAccess(permissions, module, access));
  };

  const model = buildPermissionMatrixModel(modules, permissions);

  return (
    <div className="border rounded-lg overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[200px]">Module</TableHead>
            {model.columns.map((level) => (
              <TableHead key={level} className="text-center capitalize w-[100px]">
                {level}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {model.rows.map((row) => (
            <TableRow key={row.key}>
              <TableCell className="font-medium">{row.label}</TableCell>
              {row.cells.map((cell) => (
                <TableCell key={cell.level} className="text-center">
                  <Checkbox
                    checked={cell.checked}
                    onCheckedChange={() => setAccess(row.key, cell.level)}
                    disabled={disabled}
                  />
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
