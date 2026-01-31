"use client"

import { useState, useEffect } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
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
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Loader2 } from "lucide-react"
import type { Field, FieldCreate, FieldUpdate, TableLink } from "@/types/domain-modeling"
import {
  createField,
  updateField,
  deleteField,
  getTableColumns,
} from "@/lib/domain-modeling-api"

interface TableColumn {
  name: string
  type: string
  nullable: boolean
}

interface FieldEditorProps {
  domainId: string
  entityId: string
  tableLinks: TableLink[]
  field?: Field // If provided, we're editing; otherwise creating
  open: boolean
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}

export function FieldEditor({
  domainId,
  entityId,
  tableLinks,
  field,
  open,
  onOpenChange,
  onSaved,
}: FieldEditorProps) {
  const isEditing = !!field

  // Form state
  const [sourceTableId, setSourceTableId] = useState(field?.source_table_id || "")
  const [sourceColumn, setSourceColumn] = useState(field?.source_column || "")
  const [name, setName] = useState(field?.name || "")
  const [displayName, setDisplayName] = useState(field?.display_name || "")
  const [description, setDescription] = useState(field?.description || "")
  const [dataType, setDataType] = useState(field?.data_type || "")
  const [isDimension, setIsDimension] = useState(field?.is_dimension ?? true)
  const [isVisible, setIsVisible] = useState(field?.is_visible ?? true)
  const [format, setFormat] = useState(field?.format || "none")

  // Column loading state
  const [columns, setColumns] = useState<TableColumn[]>([])
  const [isLoadingColumns, setIsLoadingColumns] = useState(false)

  // Save/delete state
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [isDeleting, setIsDeleting] = useState(false)

  // Reset form when dialog opens/closes or field changes
  useEffect(() => {
    if (open) {
      if (field) {
        setSourceTableId(field.source_table_id || "")
        setSourceColumn(field.source_column || "")
        setName(field.name)
        setDisplayName(field.display_name)
        setDescription(field.description || "")
        setDataType(field.data_type)
        setIsDimension(field.is_dimension)
        setIsVisible(field.is_visible)
        setFormat(field.format || "none")
      } else {
        // Creating new - reset to defaults
        setSourceTableId("")
        setSourceColumn("")
        setName("")
        setDisplayName("")
        setDescription("")
        setDataType("")
        setIsDimension(true)
        setIsVisible(true)
        setFormat("none")
        setColumns([])
      }
      setError(null)
    }
  }, [open, field])

  // Load columns when table selection changes
  useEffect(() => {
    if (sourceTableId && !isEditing) {
      const tableLink = tableLinks.find(t => t.id === sourceTableId)
      if (tableLink) {
        setIsLoadingColumns(true)
        getTableColumns(tableLink.table_identifier)
          .then((result) => {
            // Map API response to component's expected format
            setColumns(result.columns.map(col => ({
              name: col.name,
              type: col.type,
              nullable: col.nullable,
            })))
          })
          .catch((err) => {
            console.error("Failed to load columns:", err)
            setColumns([])
          })
          .finally(() => setIsLoadingColumns(false))
      }
    }
  }, [sourceTableId, tableLinks, isEditing])

  // Auto-fill name and type when column is selected
  const handleColumnChange = (columnName: string) => {
    setSourceColumn(columnName)
    const col = columns.find(c => c.name === columnName)
    if (col) {
      // Auto-generate name from column (snake_case)
      const autoName = columnName.toLowerCase().replace(/[^a-z0-9]+/g, "_")
      setName(autoName)
      // Auto-generate display name
      setDisplayName(columnName.replace(/_/g, " ").replace(/\b\w/g, l => l.toUpperCase()))
      setDataType(col.type)
    }
  }

  const handleSave = async () => {
    setError(null)
    setIsSaving(true)

    try {
      if (isEditing && field) {
        // Update existing field
        const update: FieldUpdate = {
          display_name: displayName,
          description: description || undefined,
          is_dimension: isDimension,
          is_visible: isVisible,
          format: format === "none" ? undefined : format,
        }
        await updateField(domainId, entityId, field.id, update)
      } else {
        // Create new field
        const create: FieldCreate = {
          name,
          display_name: displayName,
          description: description || undefined,
          source_table_id: sourceTableId,
          source_column: sourceColumn,
          data_type: dataType,
          is_dimension: isDimension,
          is_visible: isVisible,
          format: format === "none" ? undefined : format,
        }
        await createField(domainId, entityId, create)
      }

      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to save field:", err)
      setError(err instanceof Error ? err.message : "Failed to save field")
    } finally {
      setIsSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!field) return

    setIsDeleting(true)
    try {
      await deleteField(domainId, entityId, field.id)
      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to delete field:", err)
      setError(err instanceof Error ? err.message : "Failed to delete field")
    } finally {
      setIsDeleting(false)
      setShowDeleteConfirm(false)
    }
  }

  const isValid = isEditing
    ? displayName.trim().length > 0
    : sourceTableId && sourceColumn && name.trim().length > 0 && displayName.trim().length > 0

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-[500px]">
          <DialogHeader>
            <DialogTitle>{isEditing ? "Edit Field" : "Add Field"}</DialogTitle>
            <DialogDescription>
              {isEditing
                ? "Update field properties. Name and source cannot be changed."
                : "Add a field from a linked table to this entity."}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-4">
            {/* Source Table Selection (create only) */}
            {!isEditing && (
              <div className="space-y-2">
                <Label>Source Table</Label>
                <Select value={sourceTableId} onValueChange={setSourceTableId}>
                  <SelectTrigger>
                    <SelectValue placeholder="Select a linked table" />
                  </SelectTrigger>
                  <SelectContent>
                    {tableLinks.map((link) => (
                      <SelectItem key={link.id} value={link.id}>
                        {link.alias}
                        <span className="text-muted-foreground ml-2 text-xs">
                          ({link.table_identifier.split(".").pop()})
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}

            {/* Column Selection (create only) */}
            {!isEditing && sourceTableId && (
              <div className="space-y-2">
                <Label>Column</Label>
                {isLoadingColumns ? (
                  <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Loading columns...
                  </div>
                ) : (
                  <Select value={sourceColumn} onValueChange={handleColumnChange}>
                    <SelectTrigger>
                      <SelectValue placeholder="Select a column" />
                    </SelectTrigger>
                    <SelectContent>
                      {columns.map((col) => (
                        <SelectItem key={col.name} value={col.name}>
                          {col.name}
                          <span className="text-muted-foreground ml-2 text-xs">
                            {col.type}
                          </span>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>
            )}

            {/* Name (create only - shows as readonly when editing) */}
            <div className="space-y-2">
              <Label>Field Name</Label>
              {isEditing ? (
                <p className="text-sm text-muted-foreground">{field?.name}</p>
              ) : (
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
                  placeholder="field_name"
                />
              )}
            </div>

            {/* Display Name */}
            <div className="space-y-2">
              <Label>Display Name</Label>
              <Input
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="Field Name"
              />
            </div>

            {/* Description */}
            <div className="space-y-2">
              <Label>Description</Label>
              <Textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Optional description"
                rows={2}
              />
            </div>

            {/* Data Type (readonly when editing) */}
            {isEditing && (
              <div className="space-y-2">
                <Label>Data Type</Label>
                <p className="text-sm text-muted-foreground">{field?.data_type}</p>
              </div>
            )}

            {/* Format */}
            <div className="space-y-2">
              <Label>Format</Label>
              <Select value={format} onValueChange={setFormat}>
                <SelectTrigger>
                  <SelectValue placeholder="None" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">None</SelectItem>
                  <SelectItem value="currency">Currency ($1,234.56)</SelectItem>
                  <SelectItem value="percentage">Percentage (12.3%)</SelectItem>
                  <SelectItem value="number">Number (1,234)</SelectItem>
                  <SelectItem value="date">Date</SelectItem>
                  <SelectItem value="datetime">Date & Time</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {/* Toggles */}
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label>Dimension</Label>
                <p className="text-xs text-muted-foreground">
                  Can be used for grouping
                </p>
              </div>
              <Switch
                checked={isDimension}
                onCheckedChange={setIsDimension}
              />
            </div>

            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label>Visible</Label>
                <p className="text-xs text-muted-foreground">
                  Show in generated view
                </p>
              </div>
              <Switch
                checked={isVisible}
                onCheckedChange={setIsVisible}
              />
            </div>

            {error && (
              <p className="text-sm text-destructive">{error}</p>
            )}
          </div>

          <DialogFooter className="flex justify-between">
            {isEditing && (
              <Button
                variant="destructive"
                onClick={() => setShowDeleteConfirm(true)}
                disabled={isSaving || isDeleting}
              >
                Delete
              </Button>
            )}
            <div className="flex gap-2 ml-auto">
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handleSave} disabled={!isValid || isSaving}>
                {isSaving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                {isEditing ? "Save Changes" : "Add Field"}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation */}
      <AlertDialog open={showDeleteConfirm} onOpenChange={setShowDeleteConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Field</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete "{field?.display_name}"? This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {isDeleting && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
