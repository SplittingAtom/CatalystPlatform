"use client";

/**
 * Reorder Form
 * Configuration form for reorder operation
 */

import { useState, useEffect } from "react";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { GripVertical, ArrowUp, ArrowDown } from "lucide-react";

interface ReorderFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function ReorderForm({ config, onChange, columns, columnTypes }: ReorderFormProps) {
  const orderedColumns = (config.columns as string[]) || [];
  const [localOrder, setLocalOrder] = useState<string[]>([]);

  // Initialize with all columns if not set
  useEffect(() => {
    if (orderedColumns.length === 0) {
      setLocalOrder(columns);
      onChange({ ...config, columns: columns });
    } else {
      setLocalOrder(orderedColumns);
    }
  }, []);

  function moveUp(index: number) {
    if (index === 0) return;
    const newOrder = [...localOrder];
    [newOrder[index - 1], newOrder[index]] = [newOrder[index], newOrder[index - 1]];
    setLocalOrder(newOrder);
    onChange({ ...config, columns: newOrder });
  }

  function moveDown(index: number) {
    if (index === localOrder.length - 1) return;
    const newOrder = [...localOrder];
    [newOrder[index], newOrder[index + 1]] = [newOrder[index + 1], newOrder[index]];
    setLocalOrder(newOrder);
    onChange({ ...config, columns: newOrder });
  }

  function resetOrder() {
    setLocalOrder(columns);
    onChange({ ...config, columns: columns });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Label>Column Order</Label>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={resetOrder}
          className="h-7 text-xs"
        >
          Reset
        </Button>
      </div>

      <div className="space-y-1 max-h-[300px] overflow-y-auto border rounded-md p-2">
        {localOrder.map((column, index) => (
          <div
            key={column}
            className="flex items-center gap-2 p-2 rounded bg-muted/50 hover:bg-muted"
          >
            <GripVertical className="h-4 w-4 text-muted-foreground flex-shrink-0" />
            <div className="flex-1 min-w-0">
              <div className="text-sm truncate">{column}</div>
              <div className="text-xs text-muted-foreground">
                {columnTypes[column] || "unknown"}
              </div>
            </div>
            <div className="flex gap-1">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-6 w-6 p-0"
                onClick={() => moveUp(index)}
                disabled={index === 0}
              >
                <ArrowUp className="h-3 w-3" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-6 w-6 p-0"
                onClick={() => moveDown(index)}
                disabled={index === localOrder.length - 1}
              >
                <ArrowDown className="h-3 w-3" />
              </Button>
            </div>
          </div>
        ))}
      </div>

      <p className="text-xs text-muted-foreground">
        Use arrows to reorder columns. The new order will be applied to the dataframe.
      </p>
    </div>
  );
}
