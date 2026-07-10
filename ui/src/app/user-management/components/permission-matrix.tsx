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
import { ACCESS_LEVELS, FALLBACK_MODULES } from "./constants";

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

  const getAccess = (module: Module): AccessLevel => {
    const perm = permissions.find((p) => p.module === module);
    return perm?.access || "none";
  };

  const setAccess = (module: Module, access: AccessLevel) => {
    const newPermissions = permissions.filter((p) => p.module !== module);
    if (access !== "none") {
      newPermissions.push({ module, access });
    }
    onChange(newPermissions);
  };

  return (
    <div className="border rounded-lg overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[200px]">Module</TableHead>
            {ACCESS_LEVELS.map((level) => (
              <TableHead key={level} className="text-center capitalize w-[100px]">
                {level}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {modules.map((module) => (
            <TableRow key={module.key}>
              <TableCell className="font-medium">
                {module.display_name}
              </TableCell>
              {ACCESS_LEVELS.map((level) => (
                <TableCell key={level} className="text-center">
                  <Checkbox
                    checked={getAccess(module.key) === level}
                    onCheckedChange={() => setAccess(module.key, level)}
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
