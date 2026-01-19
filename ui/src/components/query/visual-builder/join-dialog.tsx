"use client";

import { useState, useEffect } from "react";
import { Link2, Trash2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { CanvasTable, JoinConfig, JoinType, JoinSuggestion } from "../types";

interface JoinDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  leftTable: CanvasTable | null;
  rightTable: CanvasTable | null;
  existingJoin?: JoinConfig;
  suggestions?: JoinSuggestion[];
  onSave: (join: Omit<JoinConfig, "id">) => void;
  onDelete?: (joinId: string) => void;
}

const JOIN_TYPES: { value: JoinType; label: string; description: string }[] = [
  { value: "INNER", label: "Inner Join", description: "Only matching rows from both tables" },
  { value: "LEFT", label: "Left Join", description: "All rows from left, matching from right" },
  { value: "RIGHT", label: "Right Join", description: "All rows from right, matching from left" },
  { value: "FULL", label: "Full Outer Join", description: "All rows from both tables" },
];

export function JoinDialog({
  open,
  onOpenChange,
  leftTable,
  rightTable,
  existingJoin,
  suggestions = [],
  onSave,
  onDelete,
}: JoinDialogProps) {
  const [leftColumn, setLeftColumn] = useState<string>("");
  const [rightColumn, setRightColumn] = useState<string>("");
  const [joinType, setJoinType] = useState<JoinType>("INNER");

  // Reset form when dialog opens or tables change
  useEffect(() => {
    if (existingJoin) {
      setLeftColumn(existingJoin.leftColumn);
      setRightColumn(existingJoin.rightColumn);
      setJoinType(existingJoin.joinType);
    } else if (suggestions.length > 0) {
      // Auto-select first high-confidence suggestion
      const highConfidence = suggestions.find((s) => s.confidence === "high");
      if (highConfidence) {
        setLeftColumn(highConfidence.leftColumn);
        setRightColumn(highConfidence.rightColumn);
        setJoinType("INNER");
      } else {
        setLeftColumn("");
        setRightColumn("");
        setJoinType("INNER");
      }
    } else {
      setLeftColumn("");
      setRightColumn("");
      setJoinType("INNER");
    }
  }, [existingJoin, suggestions, open]);

  if (!leftTable || !rightTable) return null;

  function handleSave() {
    if (!leftColumn || !rightColumn || !leftTable || !rightTable) return;

    onSave({
      leftTableId: leftTable.id,
      rightTableId: rightTable.id,
      leftColumn,
      rightColumn,
      joinType,
    });
    onOpenChange(false);
  }

  function handleDelete() {
    if (existingJoin && onDelete) {
      onDelete(existingJoin.id);
      onOpenChange(false);
    }
  }

  function applySuggestion(suggestion: JoinSuggestion) {
    setLeftColumn(suggestion.leftColumn);
    setRightColumn(suggestion.rightColumn);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Link2 className="h-5 w-5" />
            {existingJoin ? "Edit Join" : "Create Join"}
          </DialogTitle>
          <DialogDescription>
            Configure how {leftTable.schema.table} and {rightTable.schema.table} are joined
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Join Suggestions */}
          {suggestions.length > 0 && !existingJoin && (
            <div className="space-y-2">
              <Label className="text-xs text-muted-foreground">Suggested Joins</Label>
              <div className="flex flex-wrap gap-2">
                {suggestions.slice(0, 3).map((suggestion, idx) => (
                  <Button
                    key={idx}
                    variant="outline"
                    size="sm"
                    className="text-xs"
                    onClick={() => applySuggestion(suggestion)}
                  >
                    <Badge
                      variant={
                        suggestion.confidence === "high"
                          ? "default"
                          : suggestion.confidence === "medium"
                          ? "secondary"
                          : "outline"
                      }
                      className="mr-2 text-[10px]"
                    >
                      {suggestion.confidence}
                    </Badge>
                    {suggestion.leftColumn} = {suggestion.rightColumn}
                  </Button>
                ))}
              </div>
            </div>
          )}

          {/* Join Type */}
          <div className="space-y-2">
            <Label>Join Type</Label>
            <Select value={joinType} onValueChange={(v) => setJoinType(v as JoinType)}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {JOIN_TYPES.map((type) => (
                  <SelectItem key={type.value} value={type.value}>
                    <div className="flex flex-col">
                      <span>{type.label}</span>
                      <span className="text-xs text-muted-foreground">
                        {type.description}
                      </span>
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Column Selection */}
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label className="text-xs">
                {leftTable.schema.table}
              </Label>
              <Select value={leftColumn} onValueChange={setLeftColumn}>
                <SelectTrigger>
                  <SelectValue placeholder="Select column" />
                </SelectTrigger>
                <SelectContent>
                  {leftTable.schema.columns.map((col) => (
                    <SelectItem key={col.name} value={col.name}>
                      <span className="font-mono text-xs">{col.name}</span>
                      <Badge variant="outline" className="ml-2 text-[10px]">
                        {col.type}
                      </Badge>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <Label className="text-xs">
                {rightTable.schema.table}
              </Label>
              <Select value={rightColumn} onValueChange={setRightColumn}>
                <SelectTrigger>
                  <SelectValue placeholder="Select column" />
                </SelectTrigger>
                <SelectContent>
                  {rightTable.schema.columns.map((col) => (
                    <SelectItem key={col.name} value={col.name}>
                      <span className="font-mono text-xs">{col.name}</span>
                      <Badge variant="outline" className="ml-2 text-[10px]">
                        {col.type}
                      </Badge>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
        </div>

        <DialogFooter className="flex justify-between">
          <div>
            {existingJoin && onDelete && (
              <Button variant="destructive" size="sm" onClick={handleDelete}>
                <Trash2 className="h-4 w-4 mr-1" />
                Delete Join
              </Button>
            )}
          </div>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={!leftColumn || !rightColumn}>
              {existingJoin ? "Update" : "Create"} Join
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
