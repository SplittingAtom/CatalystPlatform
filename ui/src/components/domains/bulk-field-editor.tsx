"use client"

import { useState, useEffect } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Switch } from "@/components/ui/switch"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Loader2, X, AlertCircle } from "lucide-react"
import type { TableLink, FieldCreate, Field } from "@/types/domain-modeling"
import { createField, getTableColumns, listFields } from "@/lib/domain-modeling-api"

interface TableColumn {
  name: string
  type: string
  nullable: boolean
}

interface FieldRow {
  id: string // temporary id for tracking
  sourceColumn: string
  name: string
  displayName: string
  dataType: string
  isDimension: boolean
  isVisible: boolean
  format: string
  included: boolean
}

interface BulkFieldEditorProps {
  domainId: string
  entityId: string
  tableLinks: TableLink[]
  open: boolean
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}

const FORMAT_OPTIONS = [
  { value: "none", label: "None" },
  { value: "currency", label: "Currency" },
  { value: "percentage", label: "Percentage" },
  { value: "number", label: "Number" },
  { value: "date", label: "Date" },
  { value: "datetime", label: "DateTime" },
]

function generateFieldName(columnName: string, tableAlias?: string): string {
  const baseName = columnName.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")
  if (tableAlias) {
    const aliasPrefix = tableAlias.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")
    return `${aliasPrefix}_${baseName}`
  }
  return baseName
}

function generateDisplayName(columnName: string, tableAlias?: string): string {
  const baseName = columnName
    .replace(/_/g, " ")
    .replace(/\b\w/g, (l) => l.toUpperCase())
  if (tableAlias) {
    return `${baseName} (${tableAlias})`
  }
  return baseName
}

function getDefaultFormat(dataType: string): string {
  const lowerType = dataType.toLowerCase()
  // Check for datetime/timestamp types first (more specific)
  if (lowerType.includes("timestamp") || lowerType.includes("datetime")) {
    return "datetime"
  }
  // Then check for date type
  if (lowerType === "date" || lowerType.includes("date")) {
    return "date"
  }
  return "none"
}

export function BulkFieldEditor({
  domainId,
  entityId,
  tableLinks,
  open,
  onOpenChange,
  onSaved,
}: BulkFieldEditorProps) {
  const [selectedTableId, setSelectedTableId] = useState<string>("")
  const [columns, setColumns] = useState<TableColumn[]>([])
  const [fieldRows, setFieldRows] = useState<FieldRow[]>([])
  const [existingFields, setExistingFields] = useState<Field[]>([])
  const [isLoadingColumns, setIsLoadingColumns] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saveProgress, setSaveProgress] = useState<{ current: number; total: number } | null>(null)

  // Reset state when dialog opens
  useEffect(() => {
    if (open) {
      setSelectedTableId("")
      setColumns([])
      setFieldRows([])
      setError(null)
      setSaveProgress(null)
      // Load existing fields to check for duplicates
      listFields(domainId, entityId)
        .then(setExistingFields)
        .catch(console.error)
    }
  }, [open, domainId, entityId])

  // Load columns when table is selected
  useEffect(() => {
    if (!selectedTableId) {
      setColumns([])
      setFieldRows([])
      return
    }

    const tableLink = tableLinks.find((t) => t.id === selectedTableId)
    if (!tableLink) return

    setIsLoadingColumns(true)
    setError(null)

    getTableColumns(tableLink.table_identifier)
      .then((result) => {
        const cols = result.columns.map((col) => ({
          name: col.name,
          type: col.type,
          nullable: col.nullable,
        }))
        setColumns(cols)

        // Create field rows for each column
        const existingFieldNames = new Set(existingFields.map((f) => f.name))
        const rows: FieldRow[] = cols.map((col, idx) => {
          const baseFieldName = generateFieldName(col.name)
          const prefixedFieldName = generateFieldName(col.name, tableLink.alias)

          // Use prefixed name if base name already exists
          const needsPrefix = existingFieldNames.has(baseFieldName)
          const fieldName = needsPrefix ? prefixedFieldName : baseFieldName
          const displayName = needsPrefix
            ? generateDisplayName(col.name, tableLink.alias)
            : generateDisplayName(col.name)

          // Check if even the prefixed name exists (exact duplicate)
          const alreadyExists = existingFieldNames.has(fieldName)

          return {
            id: `temp-${idx}`,
            sourceColumn: col.name,
            name: fieldName,
            displayName: displayName,
            dataType: col.type,
            isDimension: true,
            isVisible: true,
            format: getDefaultFormat(col.type),
            included: !alreadyExists, // Exclude if already exists
          }
        })
        setFieldRows(rows)
      })
      .catch((err) => {
        console.error("Failed to load columns:", err)
        setError(err instanceof Error ? err.message : "Failed to load columns")
        setColumns([])
        setFieldRows([])
      })
      .finally(() => setIsLoadingColumns(false))
  }, [selectedTableId, tableLinks, existingFields])

  const handleRemoveRow = (id: string) => {
    setFieldRows((rows) =>
      rows.map((row) => (row.id === id ? { ...row, included: false } : row))
    )
  }

  const handleRestoreRow = (id: string) => {
    setFieldRows((rows) =>
      rows.map((row) => (row.id === id ? { ...row, included: true } : row))
    )
  }

  const handleFieldChange = (
    id: string,
    field: keyof FieldRow,
    value: string | boolean
  ) => {
    setFieldRows((rows) =>
      rows.map((row) => (row.id === id ? { ...row, [field]: value } : row))
    )
  }

  const handleSave = async () => {
    const includedRows = fieldRows.filter((r) => r.included)
    if (includedRows.length === 0) {
      setError("No fields to add")
      return
    }

    setError(null)
    setIsSaving(true)
    setSaveProgress({ current: 0, total: includedRows.length })

    try {
      for (let i = 0; i < includedRows.length; i++) {
        const row = includedRows[i]
        const fieldData: FieldCreate = {
          name: row.name,
          display_name: row.displayName,
          source_table_id: selectedTableId,
          source_column: row.sourceColumn,
          data_type: row.dataType,
          is_dimension: row.isDimension,
          is_visible: row.isVisible,
          format: row.format === "none" ? undefined : row.format,
          sort_order: existingFields.length + i,
        }
        await createField(domainId, entityId, fieldData)
        setSaveProgress({ current: i + 1, total: includedRows.length })
      }

      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to save fields:", err)
      setError(err instanceof Error ? err.message : "Failed to save fields")
    } finally {
      setIsSaving(false)
      setSaveProgress(null)
    }
  }

  const includedCount = fieldRows.filter((r) => r.included).length
  const excludedCount = fieldRows.filter((r) => !r.included).length
  const selectedTable = tableLinks.find((t) => t.id === selectedTableId)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[900px] max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>Add Fields from Table</DialogTitle>
          <DialogDescription>
            Select a linked table and configure which columns to add as fields.
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 space-y-4 overflow-hidden">
          {/* Table Selector */}
          <div className="space-y-2">
            <Select value={selectedTableId} onValueChange={setSelectedTableId}>
              <SelectTrigger>
                <SelectValue placeholder="Select a linked table" />
              </SelectTrigger>
              <SelectContent>
                {tableLinks.map((link) => (
                  <SelectItem key={link.id} value={link.id}>
                    {link.alias}
                    <span className="text-muted-foreground ml-2 text-xs">
                      ({link.table_identifier})
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Loading State */}
          {isLoadingColumns && (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin mr-2" />
              <span>Loading columns...</span>
            </div>
          )}

          {/* Fields Grid */}
          {!isLoadingColumns && fieldRows.length > 0 && (
            <>
              <div className="text-sm text-muted-foreground">
                {includedCount} field{includedCount !== 1 ? "s" : ""} to add
                {excludedCount > 0 && (
                  <span className="ml-2">
                    ({excludedCount} excluded)
                  </span>
                )}
              </div>

              <ScrollArea className="h-[400px] border rounded-md">
                <Table>
                  <TableHeader className="sticky top-0 bg-background z-10">
                    <TableRow>
                      <TableHead className="w-[40px]"></TableHead>
                      <TableHead className="w-[120px]">Column</TableHead>
                      <TableHead className="w-[140px]">Field Name</TableHead>
                      <TableHead className="w-[160px]">Display Name</TableHead>
                      <TableHead className="w-[80px]">Type</TableHead>
                      <TableHead className="w-[70px] text-center">Dim</TableHead>
                      <TableHead className="w-[70px] text-center">Visible</TableHead>
                      <TableHead className="w-[100px]">Format</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {fieldRows.map((row) => (
                      <TableRow
                        key={row.id}
                        className={!row.included ? "opacity-40 bg-muted/30" : ""}
                      >
                        <TableCell className="p-1">
                          {row.included ? (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-7 w-7 text-muted-foreground hover:text-destructive"
                              onClick={() => handleRemoveRow(row.id)}
                              aria-label="Remove field"
                            >
                              <X className="h-4 w-4" />
                            </Button>
                          ) : (
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-7 px-2 text-xs"
                              onClick={() => handleRestoreRow(row.id)}
                            >
                              Restore
                            </Button>
                          )}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {row.sourceColumn}
                        </TableCell>
                        <TableCell className="p-1">
                          <Input
                            value={row.name}
                            onChange={(e) =>
                              handleFieldChange(
                                row.id,
                                "name",
                                e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_")
                              )
                            }
                            className="h-7 text-xs font-mono"
                            disabled={!row.included}
                          />
                        </TableCell>
                        <TableCell className="p-1">
                          <Input
                            value={row.displayName}
                            onChange={(e) =>
                              handleFieldChange(row.id, "displayName", e.target.value)
                            }
                            className="h-7 text-xs"
                            disabled={!row.included}
                          />
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground">
                          {row.dataType}
                        </TableCell>
                        <TableCell className="text-center p-1">
                          <Switch
                            checked={row.isDimension}
                            onCheckedChange={(checked) =>
                              handleFieldChange(row.id, "isDimension", checked)
                            }
                            disabled={!row.included}
                            className="scale-75"
                          />
                        </TableCell>
                        <TableCell className="text-center p-1">
                          <Switch
                            checked={row.isVisible}
                            onCheckedChange={(checked) =>
                              handleFieldChange(row.id, "isVisible", checked)
                            }
                            disabled={!row.included}
                            className="scale-75"
                          />
                        </TableCell>
                        <TableCell className="p-1">
                          <Select
                            value={row.format}
                            onValueChange={(value) =>
                              handleFieldChange(row.id, "format", value)
                            }
                            disabled={!row.included}
                          >
                            <SelectTrigger className="h-7 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {FORMAT_OPTIONS.map((opt) => (
                                <SelectItem key={opt.value} value={opt.value}>
                                  {opt.label}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </ScrollArea>
            </>
          )}

          {/* Empty State */}
          {!isLoadingColumns && selectedTableId && fieldRows.length === 0 && (
            <div className="text-center py-8 text-muted-foreground">
              No columns found in this table.
            </div>
          )}

          {/* Error */}
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {/* Save Progress */}
          {saveProgress && (
            <div className="text-sm text-muted-foreground">
              Creating fields... {saveProgress.current} / {saveProgress.total}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isSaving}>
            Cancel
          </Button>
          <Button
            onClick={handleSave}
            disabled={isSaving || includedCount === 0}
          >
            {isSaving ? (
              <>
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                Adding Fields...
              </>
            ) : (
              `Add ${includedCount} Field${includedCount !== 1 ? "s" : ""}`
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
