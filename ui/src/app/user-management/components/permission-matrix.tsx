"use client";

import { Checkbox } from "@/components/ui/checkbox";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Permission, Module, AccessLevel } from "@/types/auth";
import { MODULES, ACCESS_LEVELS, MODULE_DISPLAY_NAMES } from "./constants";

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
          {MODULES.map((module) => (
            <TableRow key={module}>
              <TableCell className="font-medium">
                {MODULE_DISPLAY_NAMES[module]}
              </TableCell>
              {ACCESS_LEVELS.map((level) => (
                <TableCell key={level} className="text-center">
                  <Checkbox
                    checked={getAccess(module) === level}
                    onCheckedChange={() => setAccess(module, level)}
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
