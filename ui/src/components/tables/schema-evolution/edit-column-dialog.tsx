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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Loader2, AlertCircle, Edit, Type, FileText, ArrowRightLeft } from "lucide-react";
import { renameColumn, updateColumn, reorderColumn } from "@/lib/api";
import {
  isValidColumnName,
  isTypeWideningAllowed,
  type ColumnDefinition,
} from "@/types/tables";

interface EditColumnDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  column: ColumnDefinition | null;
  existingColumns: ColumnDefinition[];
  onSuccess: (newSchema: ColumnDefinition[]) => void;
}

type EditTab = "rename" | "type" | "position";

export function EditColumnDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  column,
  existingColumns,
  onSuccess,
}: EditColumnDialogProps) {
  const [activeTab, setActiveTab] = useState<EditTab>("rename");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Rename state
  const [newName, setNewName] = useState("");

  // Type/doc state
  const [newType, setNewType] = useState("");
  const [doc, setDoc] = useState("");
  const [makeOptional, setMakeOptional] = useState(false);

  // Position state
  const [position, setPosition] = useState<string>("first");

  // Reset form when dialog opens or column changes
  useEffect(() => {
    if (open && column) {
      setNewName(column.name);
      setNewType("");
      setDoc(column.doc || "");
      setMakeOptional(false);
      setPosition("first");
      setError(null);
      setActiveTab("rename");
    }
  }, [open, column]);

  if (!column) return null;

  // Validation for rename
  const nameError = newName && newName !== column.name && !isValidColumnName(newName)
    ? "Must be lowercase, start with letter, contain only letters, numbers, underscores"
    : null;

  const duplicateError = newName && newName !== column.name &&
    existingColumns.some(c => c.name === newName)
    ? `Column "${newName}" already exists`
    : null;

  const renameValid = newName && newName !== column.name && !nameError && !duplicateError;

  // Get available type widenings
  const availableWidenings = getAvailableWidenings(column.type);

  // Type update validation
  const typeUpdateValid = newType && isTypeWideningAllowed(column.type, newType);
  const docChanged = doc !== (column.doc || "");
  const canMakeOptional = !column.nullable;
  const updateValid = typeUpdateValid || docChanged || (makeOptional && canMakeOptional);

  // Position validation
  const positionValid = position !== "";

  async function handleRename() {
    if (!renameValid || !column) return;

    setLoading(true);
    setError(null);

    const result = await renameColumn(namespace, tableName, column.name, {
      new_name: newName,
    });

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data) {
      onSuccess(result.data.schema);
      onOpenChange(false);
    }
  }

  async function handleUpdateType() {
    if (!updateValid || !column) return;

    setLoading(true);
    setError(null);

    const result = await updateColumn(namespace, tableName, column.name, {
      new_type: typeUpdateValid ? newType : undefined,
      doc: docChanged ? doc : undefined,
      make_optional: makeOptional && canMakeOptional,
    });

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data) {
      onSuccess(result.data.schema);
      onOpenChange(false);
    }
  }

  async function handleReorder() {
    if (!positionValid || !column) return;

    setLoading(true);
    setError(null);

    const result = await reorderColumn(namespace, tableName, column.name, {
      position,
    });

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data) {
      onSuccess(result.data.schema);
      onOpenChange(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Edit className="h-5 w-5" />
            Edit Column: {column.name}
          </DialogTitle>
          <DialogDescription>
            Modify column properties in{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as EditTab)}>
          <TabsList className="grid w-full grid-cols-3">
            <TabsTrigger value="rename" className="flex items-center gap-1">
              <Type className="h-3.5 w-3.5" />
              Rename
            </TabsTrigger>
            <TabsTrigger value="type" className="flex items-center gap-1">
              <FileText className="h-3.5 w-3.5" />
              Properties
            </TabsTrigger>
            <TabsTrigger value="position" className="flex items-center gap-1">
              <ArrowRightLeft className="h-3.5 w-3.5" />
              Position
            </TabsTrigger>
          </TabsList>

          {/* Rename Tab */}
          <TabsContent value="rename" className="space-y-4">
            <div className="grid gap-2">
              <Label htmlFor="newName">New Column Name</Label>
              <Input
                id="newName"
                value={newName}
                onChange={(e) => setNewName(e.target.value.toLowerCase())}
                placeholder="column_name"
                className={(nameError || duplicateError) ? "border-destructive" : ""}
              />
              {(nameError || duplicateError) && (
                <p className="text-sm text-destructive">
                  {nameError || duplicateError}
                </p>
              )}
            </div>

            {error && activeTab === "rename" && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handleRename} disabled={!renameValid || loading}>
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Rename
              </Button>
            </DialogFooter>
          </TabsContent>

          {/* Properties Tab */}
          <TabsContent value="type" className="space-y-4">
            {/* Current Type Info */}
            <div className="flex items-center gap-2 text-sm">
              <span className="text-muted-foreground">Current type:</span>
              <Badge variant="secondary">{column.type}</Badge>
              {column.nullable ? (
                <Badge variant="outline">Nullable</Badge>
              ) : (
                <Badge>Required</Badge>
              )}
            </div>

            {/* Type Widening */}
            <div className="grid gap-2">
              <Label>Widen Type</Label>
              {availableWidenings.length > 0 ? (
                <Select value={newType} onValueChange={setNewType}>
                  <SelectTrigger>
                    <SelectValue placeholder="Keep current type" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="">Keep current type</SelectItem>
                    {availableWidenings.map((type) => (
                      <SelectItem key={type} value={type}>
                        Widen to {type}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <p className="text-sm text-muted-foreground">
                  No type widenings available for {column.type}
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                Only int→long and float→double widenings are supported.
              </p>
            </div>

            {/* Make Optional */}
            {canMakeOptional && (
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <Label htmlFor="makeOptional">Make Nullable</Label>
                  <p className="text-sm text-muted-foreground">
                    Allow NULL values (cannot be undone)
                  </p>
                </div>
                <Switch
                  id="makeOptional"
                  checked={makeOptional}
                  onCheckedChange={setMakeOptional}
                />
              </div>
            )}

            {/* Documentation */}
            <div className="grid gap-2">
              <Label htmlFor="doc">Documentation</Label>
              <Textarea
                id="doc"
                value={doc}
                onChange={(e) => setDoc(e.target.value)}
                placeholder="Description of this column..."
                className="resize-none"
                rows={2}
              />
            </div>

            {error && activeTab === "type" && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handleUpdateType} disabled={!updateValid || loading}>
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Update Properties
              </Button>
            </DialogFooter>
          </TabsContent>

          {/* Position Tab */}
          <TabsContent value="position" className="space-y-4">
            <div className="grid gap-2">
              <Label>Move Column To</Label>
              <Select value={position} onValueChange={setPosition}>
                <SelectTrigger>
                  <SelectValue placeholder="Select position" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="first">First position</SelectItem>
                  {existingColumns
                    .filter((c) => c.name !== column.name)
                    .map((col) => (
                      <SelectItem key={col.field_id} value={`after:${col.name}`}>
                        After &quot;{col.name}&quot;
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>

            {error && activeTab === "position" && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handleReorder} disabled={!positionValid || loading}>
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Move Column
              </Button>
            </DialogFooter>
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

function getAvailableWidenings(currentType: string): string[] {
  const normalized = currentType.toLowerCase();
  if (normalized === "int" || normalized === "integer") {
    return ["long"];
  }
  if (normalized === "float") {
    return ["double"];
  }
  return [];
}
