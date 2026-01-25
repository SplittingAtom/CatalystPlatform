"use client";

/**
 * Window Form
 * Configuration form for window function operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { ScrollArea } from "@/components/ui/scroll-area";
import { WindowFunction } from "../types";

interface WindowFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const WINDOW_FUNCTIONS: { value: WindowFunction; label: string; description: string }[] = [
  { value: "sum", label: "Sum", description: "Cumulative sum" },
  { value: "mean", label: "Mean", description: "Cumulative average" },
  { value: "min", label: "Min", description: "Cumulative minimum" },
  { value: "max", label: "Max", description: "Cumulative maximum" },
  { value: "count", label: "Count", description: "Cumulative count" },
  { value: "rank", label: "Rank", description: "Rank with gaps" },
  { value: "dense_rank", label: "Dense Rank", description: "Rank without gaps" },
  { value: "row_number", label: "Row Number", description: "Sequential number" },
];

export function WindowForm({ config, onChange, columns, columnTypes }: WindowFormProps) {
  const column = (config.column as string) || "";
  const func = (config.function as WindowFunction) || "sum";
  const partition_by = (config.partition_by as string[]) ?? null;
  const order_by = (config.order_by as string[]) ?? null;
  const descending = (config.descending as boolean) ?? false;
  const output_column = (config.output_column as string) || "";

  function handleTogglePartition(col: string, checked: boolean) {
    const current = partition_by || [];
    const newPartition = checked
      ? [...current, col]
      : current.filter((c) => c !== col);
    onChange({ ...config, partition_by: newPartition.length > 0 ? newPartition : null });
  }

  function handleToggleOrderBy(col: string, checked: boolean) {
    const current = order_by || [];
    const newOrderBy = checked
      ? [...current, col]
      : current.filter((c) => c !== col);
    onChange({ ...config, order_by: newOrderBy.length > 0 ? newOrderBy : null });
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Column</Label>
        <Select
          value={column}
          onValueChange={(val) => onChange({ ...config, column: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {columns.map((col) => (
              <SelectItem key={col} value={col}>
                {col}
                <span className="text-xs text-muted-foreground ml-2">
                  ({columnTypes[col] || "unknown"})
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label>Window Function</Label>
        <Select
          value={func}
          onValueChange={(val) => onChange({ ...config, function: val })}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {WINDOW_FUNCTIONS.map((fn) => (
              <SelectItem key={fn.value} value={fn.value}>
                <div className="flex flex-col">
                  <span>{fn.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {fn.description}
                  </span>
                </div>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label>Partition By (Optional)</Label>
        <ScrollArea className="h-[100px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((col) => (
              <div key={col} className="flex items-center space-x-2">
                <Checkbox
                  id={`part-${col}`}
                  checked={(partition_by || []).includes(col)}
                  onCheckedChange={(checked) =>
                    handleTogglePartition(col, checked as boolean)
                  }
                />
                <label
                  htmlFor={`part-${col}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {col}
                </label>
              </div>
            ))}
          </div>
        </ScrollArea>
        <p className="text-xs text-muted-foreground">
          Group rows for window calculation
        </p>
      </div>

      <div className="space-y-2">
        <Label>Order By (Optional)</Label>
        <ScrollArea className="h-[100px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((col) => (
              <div key={col} className="flex items-center space-x-2">
                <Checkbox
                  id={`ord-${col}`}
                  checked={(order_by || []).includes(col)}
                  onCheckedChange={(checked) =>
                    handleToggleOrderBy(col, checked as boolean)
                  }
                />
                <label
                  htmlFor={`ord-${col}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {col}
                </label>
              </div>
            ))}
          </div>
        </ScrollArea>
      </div>

      <div className="flex items-center justify-between">
        <div className="space-y-0.5">
          <Label>Sort Descending</Label>
          <p className="text-xs text-muted-foreground">
            Apply to order by columns
          </p>
        </div>
        <Switch
          checked={descending}
          onCheckedChange={(checked) => onChange({ ...config, descending: checked })}
        />
      </div>

      <div className="space-y-2">
        <Label>Output Column Name</Label>
        <Input
          type="text"
          placeholder="window_result"
          value={output_column}
          onChange={(e) => onChange({ ...config, output_column: e.target.value })}
          className="w-full"
        />
      </div>
    </div>
  );
}
