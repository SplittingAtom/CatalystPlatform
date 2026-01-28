"use client";

import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import {
  Type,
  Hash,
  Calendar,
  ToggleLeft,
  Clock,
  Binary,
  List,
  FileText,
} from "lucide-react";

type InsertMode = "full-sql" | "columns-only";

interface SelectFieldsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tableName: string;
  columns: Array<{ name: string; type: string }>;
  onInsert: (text: string) => void;
  mode?: InsertMode;
}

function FieldTypeIcon({ type }: { type: string }) {
  const normalizedType = type.toLowerCase();

  if (
    normalizedType.includes("string") ||
    normalizedType.includes("varchar") ||
    normalizedType.includes("char") ||
    normalizedType.includes("text")
  ) {
    return <Type className="h-3.5 w-3.5 text-green-500" />;
  }
  if (
    normalizedType.includes("int") ||
    normalizedType.includes("long") ||
    normalizedType.includes("short") ||
    normalizedType.includes("decimal") ||
    normalizedType.includes("float") ||
    normalizedType.includes("double") ||
    normalizedType.includes("number") ||
    normalizedType.includes("numeric")
  ) {
    return <Hash className="h-3.5 w-3.5 text-blue-500" />;
  }
  if (
    normalizedType.includes("timestamp") ||
    normalizedType.includes("datetime")
  ) {
    return <Clock className="h-3.5 w-3.5 text-purple-500" />;
  }
  if (normalizedType.includes("date")) {
    return <Calendar className="h-3.5 w-3.5 text-orange-500" />;
  }
  if (normalizedType.includes("bool")) {
    return <ToggleLeft className="h-3.5 w-3.5 text-pink-500" />;
  }
  if (normalizedType.includes("binary") || normalizedType.includes("bytes")) {
    return <Binary className="h-3.5 w-3.5 text-gray-500" />;
  }
  if (normalizedType.includes("array") || normalizedType.includes("list")) {
    return <List className="h-3.5 w-3.5 text-cyan-500" />;
  }
  return <FileText className="h-3.5 w-3.5 text-muted-foreground" />;
}

export function SelectFieldsDialog({
  open,
  onOpenChange,
  tableName,
  columns,
  onInsert,
  mode = "full-sql",
}: SelectFieldsDialogProps) {
  const [selectedFields, setSelectedFields] = useState<string[]>([]);
  const [searchTerm, setSearchTerm] = useState("");

  // Reset selection when dialog opens
  useEffect(() => {
    if (open) {
      setSelectedFields([]);
      setSearchTerm("");
    }
  }, [open]);

  const filteredColumns = columns.filter((col) =>
    col.name.toLowerCase().includes(searchTerm.toLowerCase())
  );

  const toggleField = (fieldName: string) => {
    setSelectedFields((prev) =>
      prev.includes(fieldName)
        ? prev.filter((f) => f !== fieldName)
        : [...prev, fieldName]
    );
  };

  const selectAll = () => {
    // Select all visible (filtered) columns
    setSelectedFields((prev) => {
      const filteredNames = filteredColumns.map((c) => c.name);
      const newSelection = new Set([...prev, ...filteredNames]);
      return Array.from(newSelection);
    });
  };

  const clearAll = () => {
    setSelectedFields([]);
  };

  const handleInsert = () => {
    if (mode === "columns-only") {
      // Insert just the column names, comma-separated
      const columnsText = selectedFields.join(", ");
      onInsert(columnsText);
    } else {
      // Create full SQL statement
      const fieldsStr = selectedFields.join(",\n  ");
      const sql = `SELECT\n  ${fieldsStr}\nFROM ${tableName}\nLIMIT 1000`;
      onInsert(sql);
    }
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>
            {mode === "columns-only" ? "Insert Columns" : "Select Fields"}
          </DialogTitle>
          <DialogDescription className="font-mono text-xs">
            {tableName}
            {mode === "columns-only" && (
              <span className="block text-muted-foreground mt-1 font-sans">
                Select columns to insert at cursor position
              </span>
            )}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <input
            type="text"
            placeholder="Search columns..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full px-3 py-2 text-sm border rounded-md bg-background"
            autoFocus
          />
          <div className="flex items-center justify-between">
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={selectAll}>
                Select All
              </Button>
              <Button variant="outline" size="sm" onClick={clearAll}>
                Clear
              </Button>
            </div>
            <span className="text-sm text-muted-foreground">
              {selectedFields.length} of {columns.length} selected
            </span>
          </div>
        </div>

        <ScrollArea className="h-[300px] rounded-md border p-2">
          <div className="space-y-1">
            {filteredColumns.map((col) => (
              <label
                key={col.name}
                className="flex items-center gap-3 px-2 py-1.5 rounded hover:bg-accent cursor-pointer"
              >
                <Checkbox
                  checked={selectedFields.includes(col.name)}
                  onCheckedChange={() => toggleField(col.name)}
                />
                <FieldTypeIcon type={col.type} />
                <span className="font-mono text-sm flex-1 truncate">
                  {col.name}
                </span>
                <Badge variant="secondary" className="text-[10px] font-normal">
                  {col.type}
                </Badge>
              </label>
            ))}
          </div>
        </ScrollArea>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleInsert} disabled={selectedFields.length === 0}>
            {mode === "columns-only" ? "Insert Columns" : "Create SQL"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
