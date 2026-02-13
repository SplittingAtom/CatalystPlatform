"use client"

import { useState, useEffect, useCallback } from "react"
import { Loader2, AlertCircle, Plus, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { getTableColumns } from "@/lib/domain-modeling-api"
import type {
  TableLink,
  TableColumn,
  Relationship,
  RelationshipCreate,
  RelationshipUpdate,
  JoinType,
  Cardinality,
} from "@/types/domain-modeling"

interface RelationshipEditorProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  tableLinks: TableLink[]
  existingRelationship?: Relationship | null
  tableColumns: Record<string, TableColumn[]>
  onSave: (data: RelationshipCreate | RelationshipUpdate, relationshipId?: string) => Promise<void>
  onLoadColumns: (tableIdentifier: string) => Promise<void>
}

const JOIN_TYPES: { value: JoinType; label: string; description: string }[] = [
  { value: "inner", label: "Inner Join", description: "Only matching rows from both tables" },
  { value: "left", label: "Left Join", description: "All rows from left, matching from right" },
  { value: "right", label: "Right Join", description: "All rows from right, matching from left" },
  { value: "full", label: "Full Join", description: "All rows from both tables" },
]

const CARDINALITIES: { value: Cardinality; label: string; description: string }[] = [
  { value: "one_to_one", label: "1:1", description: "One record relates to one record" },
  { value: "one_to_many", label: "1:N", description: "One record relates to many records" },
  { value: "many_to_one", label: "N:1", description: "Many records relate to one record" },
  { value: "many_to_many", label: "N:N", description: "Many records relate to many records" },
]

interface ColumnPair {
  source: string
  target: string
}

export function RelationshipEditor({
  open,
  onOpenChange,
  tableLinks,
  existingRelationship,
  tableColumns,
  onSave,
  onLoadColumns,
}: RelationshipEditorProps) {
  const [sourceTableId, setSourceTableId] = useState<string>("")
  const [targetTableId, setTargetTableId] = useState<string>("")
  const [columnPairs, setColumnPairs] = useState<ColumnPair[]>([{ source: "", target: "" }])
  const [joinType, setJoinType] = useState<JoinType>("inner")
  const [cardinality, setCardinality] = useState<Cardinality>("one_to_many")
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const isEditMode = !!existingRelationship

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      if (existingRelationship) {
        // Edit mode: populate from existing relationship
        setSourceTableId(existingRelationship.source_table_id)
        setTargetTableId(existingRelationship.target_table_id)
        setJoinType(existingRelationship.join_type)
        setCardinality(existingRelationship.cardinality)

        // Build column pairs from arrays
        const pairs: ColumnPair[] = []
        const maxLen = Math.max(
          existingRelationship.source_columns.length,
          existingRelationship.target_columns.length
        )
        for (let i = 0; i < maxLen; i++) {
          pairs.push({
            source: existingRelationship.source_columns[i] || "",
            target: existingRelationship.target_columns[i] || "",
          })
        }
        setColumnPairs(pairs.length > 0 ? pairs : [{ source: "", target: "" }])
      } else {
        // Create mode: reset to defaults
        setSourceTableId("")
        setTargetTableId("")
        setColumnPairs([{ source: "", target: "" }])
        setJoinType("inner")
        setCardinality("one_to_many")
      }
      setError(null)
    }
  }, [open, existingRelationship])

  // Load columns when table selection changes
  const handleSourceTableChange = useCallback(
    async (tableId: string) => {
      setSourceTableId(tableId)
      const tableLink = tableLinks.find((t) => t.id === tableId)
      if (tableLink && !tableColumns[tableLink.table_identifier]) {
        await onLoadColumns(tableLink.table_identifier)
      }
    },
    [tableLinks, tableColumns, onLoadColumns]
  )

  const handleTargetTableChange = useCallback(
    async (tableId: string) => {
      setTargetTableId(tableId)
      const tableLink = tableLinks.find((t) => t.id === tableId)
      if (tableLink && !tableColumns[tableLink.table_identifier]) {
        await onLoadColumns(tableLink.table_identifier)
      }
    },
    [tableLinks, tableColumns, onLoadColumns]
  )

  // Get columns for a table link
  const getColumnsForTable = (tableId: string): TableColumn[] => {
    const tableLink = tableLinks.find((t) => t.id === tableId)
    if (!tableLink) return []
    return tableColumns[tableLink.table_identifier] || []
  }

  const sourceColumns = getColumnsForTable(sourceTableId)
  const targetColumns = getColumnsForTable(targetTableId)

  // Column pair management
  const addColumnPair = () => {
    setColumnPairs([...columnPairs, { source: "", target: "" }])
  }

  const removeColumnPair = (index: number) => {
    if (columnPairs.length > 1) {
      setColumnPairs(columnPairs.filter((_, i) => i !== index))
    }
  }

  const updateColumnPair = (index: number, field: "source" | "target", value: string) => {
    const updated = [...columnPairs]
    updated[index] = { ...updated[index], [field]: value }
    setColumnPairs(updated)
  }

  const handleSave = async () => {
    // Validate
    if (!sourceTableId) {
      setError("Please select a source table")
      return
    }
    if (!targetTableId) {
      setError("Please select a target table")
      return
    }
    if (sourceTableId === targetTableId) {
      setError("Source and target tables must be different")
      return
    }

    const validPairs = columnPairs.filter((p) => p.source && p.target)
    if (validPairs.length === 0) {
      setError("Please select at least one column pair")
      return
    }

    setIsLoading(true)
    setError(null)

    try {
      const sourceColumnNames = validPairs.map((p) => p.source)
      const targetColumnNames = validPairs.map((p) => p.target)

      if (isEditMode) {
        await onSave(
          {
            source_columns: sourceColumnNames,
            target_columns: targetColumnNames,
            join_type: joinType,
            cardinality,
          } as RelationshipUpdate,
          existingRelationship!.id
        )
      } else {
        await onSave({
          source_table_id: sourceTableId,
          target_table_id: targetTableId,
          source_columns: sourceColumnNames,
          target_columns: targetColumnNames,
          join_type: joinType,
          cardinality,
        } as RelationshipCreate)
      }
      onOpenChange(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save relationship")
    } finally {
      setIsLoading(false)
    }
  }

  const isValid =
    sourceTableId &&
    targetTableId &&
    sourceTableId !== targetTableId &&
    columnPairs.some((p) => p.source && p.target)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[550px]">
        <DialogHeader>
          <DialogTitle>
            {isEditMode ? "Edit Relationship" : "Create Relationship"}
          </DialogTitle>
          <DialogDescription>
            {isEditMode
              ? "Modify the join configuration between tables."
              : "Define how two tables are related within this entity."}
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          {/* Table Selection */}
          <div className="grid grid-cols-2 gap-4">
            <div className="grid gap-2">
              <Label>Source Table</Label>
              <Select
                value={sourceTableId}
                onValueChange={handleSourceTableChange}
                disabled={isEditMode}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select table..." />
                </SelectTrigger>
                <SelectContent>
                  {tableLinks.map((link) => (
                    <SelectItem key={link.id} value={link.id}>
                      <div className="flex items-center gap-2">
                        <span>{link.alias}</span>
                        <Badge variant="outline" className="text-[10px]">
                          {link.role}
                        </Badge>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="grid gap-2">
              <Label>Target Table</Label>
              <Select
                value={targetTableId}
                onValueChange={handleTargetTableChange}
                disabled={isEditMode}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select table..." />
                </SelectTrigger>
                <SelectContent>
                  {tableLinks.map((link) => (
                    <SelectItem key={link.id} value={link.id}>
                      <div className="flex items-center gap-2">
                        <span>{link.alias}</span>
                        <Badge variant="outline" className="text-[10px]">
                          {link.role}
                        </Badge>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Column Pairs */}
          <div className="grid gap-2">
            <div className="flex items-center justify-between">
              <Label>Join Columns</Label>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={addColumnPair}
                disabled={!sourceTableId || !targetTableId}
              >
                <Plus className="h-4 w-4 mr-1" />
                Add Pair
              </Button>
            </div>

            <div className="space-y-2 max-h-[200px] overflow-y-auto">
              {columnPairs.map((pair, index) => (
                <div key={index} className="flex items-center gap-2">
                  <Select
                    value={pair.source}
                    onValueChange={(v) => updateColumnPair(index, "source", v)}
                    disabled={!sourceTableId}
                  >
                    <SelectTrigger className="flex-1">
                      <SelectValue placeholder="Source column..." />
                    </SelectTrigger>
                    <SelectContent>
                      {sourceColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name}>
                          <span className="font-mono text-xs">{col.name}</span>
                          <span className="text-muted-foreground text-xs ml-2">
                            {col.type}
                          </span>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>

                  <span className="text-muted-foreground">=</span>

                  <Select
                    value={pair.target}
                    onValueChange={(v) => updateColumnPair(index, "target", v)}
                    disabled={!targetTableId}
                  >
                    <SelectTrigger className="flex-1">
                      <SelectValue placeholder="Target column..." />
                    </SelectTrigger>
                    <SelectContent>
                      {targetColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name}>
                          <span className="font-mono text-xs">{col.name}</span>
                          <span className="text-muted-foreground text-xs ml-2">
                            {col.type}
                          </span>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>

                  {columnPairs.length > 1 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8 flex-shrink-0"
                      onClick={() => removeColumnPair(index)}
                      aria-label="Remove column pair"
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  )}
                </div>
              ))}
            </div>

            {!sourceTableId || !targetTableId ? (
              <p className="text-xs text-muted-foreground">
                Select both tables to configure join columns
              </p>
            ) : sourceColumns.length === 0 || targetColumns.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin inline mr-1" />
                Loading columns...
              </p>
            ) : null}
          </div>

          {/* Join Type and Cardinality */}
          <div className="grid grid-cols-2 gap-4">
            <div className="grid gap-2">
              <Label>Join Type</Label>
              <Select value={joinType} onValueChange={(v) => setJoinType(v as JoinType)}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {JOIN_TYPES.map((jt) => (
                    <SelectItem key={jt.value} value={jt.value}>
                      <div className="flex flex-col items-start">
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

            <div className="grid gap-2">
              <Label>Cardinality</Label>
              <Select
                value={cardinality}
                onValueChange={(v) => setCardinality(v as Cardinality)}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CARDINALITIES.map((c) => (
                    <SelectItem key={c.value} value={c.value}>
                      <div className="flex flex-col items-start">
                        <span>{c.label}</span>
                        <span className="text-xs text-muted-foreground">
                          {c.description}
                        </span>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={isLoading || !isValid}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {isEditMode ? "Save Changes" : "Create Relationship"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
