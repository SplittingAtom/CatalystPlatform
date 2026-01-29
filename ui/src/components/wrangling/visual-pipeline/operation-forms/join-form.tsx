"use client";

/**
 * Join Form
 * Configuration form for join operation
 */

import { useState } from "react";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Plus, X } from "lucide-react";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";
import { JoinType } from "../types";

interface JoinFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const JOIN_TYPES: { value: JoinType; label: string; description: string }[] = [
  { value: "inner", label: "Inner", description: "Only matching rows" },
  { value: "left", label: "Left", description: "All left + matching right" },
  { value: "right", label: "Right", description: "All right + matching left" },
  { value: "outer", label: "Outer", description: "All rows from both" },
  { value: "semi", label: "Semi", description: "Left rows with match" },
  { value: "anti", label: "Anti", description: "Left rows without match" },
];

export function JoinForm({ config, onChange, columns }: JoinFormProps) {
  const right_table = (config.right_table as string) || "";
  const left_on = (config.left_on as string[]) || [];
  const right_on = (config.right_on as string[]) || [];
  const how = (config.how as JoinType) || "inner";
  const suffix = (config.suffix as string) || "_right";

  const [showColumnSelector, setShowColumnSelector] = useState(false);

  function handleToggleLeftColumn(column: string, checked: boolean) {
    const newLeftOn = checked
      ? [...left_on, column]
      : left_on.filter((c) => c !== column);
    onChange({ ...config, left_on: newLeftOn });
  }

  function handleAddJoinPair() {
    setShowColumnSelector(true);
  }

  function handleRemoveJoinColumn(index: number) {
    const newLeftOn = left_on.filter((_, i) => i !== index);
    const newRightOn = right_on.filter((_, i) => i !== index);
    onChange({ ...config, left_on: newLeftOn, right_on: newRightOn });
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Right Table</Label>
        <div className="flex gap-2">
          <Input
            type="text"
            placeholder="catalog.namespace.table"
            value={right_table}
            onChange={(e) => onChange({ ...config, right_table: e.target.value })}
            className="flex-1"
          />
          <CatalogPickerPopover
            onSelect={(id) => onChange({ ...config, right_table: id })}
            placeholder="Browse..."
          />
        </div>
        <p className="text-xs text-muted-foreground">
          Table or view to join with (full identifier)
        </p>
      </div>

      <div className="space-y-2">
        <Label>Join Type</Label>
        <Select
          value={how}
          onValueChange={(val) => onChange({ ...config, how: val })}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {JOIN_TYPES.map((jt) => (
              <SelectItem key={jt.value} value={jt.value}>
                <div className="flex flex-col">
                  <span>{jt.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {jt.description}
                  </span>
                </div>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label>Join Columns (Left Table)</Label>
        <ScrollArea className="h-[120px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((column) => (
              <div key={column} className="flex items-center space-x-2">
                <Checkbox
                  id={`left-${column}`}
                  checked={left_on.includes(column)}
                  onCheckedChange={(checked) =>
                    handleToggleLeftColumn(column, checked as boolean)
                  }
                />
                <label
                  htmlFor={`left-${column}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {column}
                </label>
              </div>
            ))}
          </div>
        </ScrollArea>
        <p className="text-xs text-muted-foreground">
          {left_on.length} columns selected for join
        </p>
      </div>

      <div className="space-y-2">
        <Label>Join Columns (Right Table)</Label>
        <Input
          type="text"
          placeholder="Comma-separated column names"
          value={right_on.join(", ")}
          onChange={(e) => {
            const cols = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
            onChange({ ...config, right_on: cols });
          }}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Column names from right table (must match left columns count)
        </p>
      </div>

      <div className="space-y-2">
        <Label>Column Suffix for Duplicates</Label>
        <Input
          type="text"
          value={suffix}
          onChange={(e) => onChange({ ...config, suffix: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Suffix added to duplicate column names from right table
        </p>
      </div>
    </div>
  );
}
