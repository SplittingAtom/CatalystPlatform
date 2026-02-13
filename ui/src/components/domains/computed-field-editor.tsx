"use client"

import { useState, useEffect } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Switch } from "@/components/ui/switch"
import { Badge } from "@/components/ui/badge"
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
import { Alert, AlertDescription } from "@/components/ui/alert"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Loader2, Info, AlertCircle } from "lucide-react"
import type { TableLink, FieldCreate, Field } from "@/types/domain-modeling"
import { createField, updateField, getTableColumns } from "@/lib/domain-modeling-api"

interface TableColumn {
  name: string
  type: string
}

interface ComputedFieldEditorProps {
  domainId: string
  entityId: string
  tableLinks: TableLink[]
  field?: Field // If provided, editing an existing computed field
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

const DATA_TYPE_OPTIONS = [
  { value: "string", label: "String" },
  { value: "long", label: "Integer" },
  { value: "double", label: "Decimal" },
  { value: "boolean", label: "Boolean" },
  { value: "date", label: "Date" },
  { value: "timestamp", label: "Timestamp" },
]

function generateFieldName(displayName: string): string {
  return displayName.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")
}

export function ComputedFieldEditor({
  domainId,
  entityId,
  tableLinks,
  field,
  open,
  onOpenChange,
  onSaved,
}: ComputedFieldEditorProps) {
  const isEditing = !!field

  // Form state
  const [name, setName] = useState("")
  const [displayName, setDisplayName] = useState("")
  const [description, setDescription] = useState("")
  const [expression, setExpression] = useState("")
  const [dataType, setDataType] = useState("string")
  const [format, setFormat] = useState("none")
  const [isDimension, setIsDimension] = useState(false)
  const [isVisible, setIsVisible] = useState(true)

  // Column reference data
  const [columnsByTable, setColumnsByTable] = useState<Record<string, TableColumn[]>>({})
  const [isLoadingColumns, setIsLoadingColumns] = useState(false)

  // Save state
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      if (field) {
        setName(field.name)
        setDisplayName(field.display_name)
        setDescription(field.description || "")
        setExpression(field.expression || "")
        setDataType(field.data_type)
        setFormat(field.format || "none")
        setIsDimension(field.is_dimension)
        setIsVisible(field.is_visible)
      } else {
        setName("")
        setDisplayName("")
        setDescription("")
        setExpression("")
        setDataType("string")
        setFormat("none")
        setIsDimension(false)
        setIsVisible(true)
      }
      setError(null)

      // Load columns for all linked tables
      loadAllColumns()
    }
  }, [open, field, tableLinks])

  const loadAllColumns = async () => {
    setIsLoadingColumns(true)
    const colsByTable: Record<string, TableColumn[]> = {}

    try {
      await Promise.all(
        tableLinks.map(async (link) => {
          try {
            const result = await getTableColumns(link.table_identifier)
            colsByTable[link.alias] = result.columns.map((c) => ({
              name: c.name,
              type: c.type,
            }))
          } catch (err) {
            console.error(`Failed to load columns for ${link.alias}:`, err)
            colsByTable[link.alias] = []
          }
        })
      )
      setColumnsByTable(colsByTable)
    } finally {
      setIsLoadingColumns(false)
    }
  }

  const handleDisplayNameChange = (value: string) => {
    setDisplayName(value)
    if (!isEditing) {
      setName(generateFieldName(value))
    }
  }

  const insertColumnRef = (alias: string, columnName: string) => {
    const ref = `${alias}.${columnName}`
    setExpression((prev) => prev + ref)
  }

  const handleSave = async () => {
    if (!expression.trim()) {
      setError("Expression is required")
      return
    }

    setError(null)
    setIsSaving(true)

    try {
      if (isEditing && field) {
        await updateField(domainId, entityId, field.id, {
          display_name: displayName,
          description: description || undefined,
          expression,
          is_dimension: isDimension,
          is_visible: isVisible,
          format: format === "none" ? undefined : format,
        })
      } else {
        const fieldData: FieldCreate = {
          name,
          display_name: displayName,
          description: description || undefined,
          expression,
          data_type: dataType,
          is_dimension: isDimension,
          is_visible: isVisible,
          format: format === "none" ? undefined : format,
        }
        await createField(domainId, entityId, fieldData)
      }

      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to save computed field:", err)
      setError(err instanceof Error ? err.message : "Failed to save computed field")
    } finally {
      setIsSaving(false)
    }
  }

  const isValid =
    name.trim().length > 0 &&
    displayName.trim().length > 0 &&
    expression.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[700px] max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>
            {isEditing ? "Edit Computed Field" : "Add Computed Field"}
          </DialogTitle>
          <DialogDescription>
            Create a field using a SQL expression that combines or transforms columns.
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 grid grid-cols-2 gap-4 overflow-hidden">
          {/* Left column - Form */}
          <div className="space-y-4 overflow-y-auto pr-2">
            {/* Display Name */}
            <div className="space-y-2">
              <Label>Display Name</Label>
              <Input
                value={displayName}
                onChange={(e) => handleDisplayNameChange(e.target.value)}
                placeholder="Full Name"
              />
            </div>

            {/* Internal Name */}
            <div className="space-y-2">
              <Label>Internal Name</Label>
              {isEditing ? (
                <p className="text-sm text-muted-foreground">{field?.name}</p>
              ) : (
                <Input
                  value={name}
                  onChange={(e) =>
                    setName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))
                  }
                  placeholder="full_name"
                  className="font-mono"
                />
              )}
            </div>

            {/* Expression */}
            <div className="space-y-2">
              <Label>Expression</Label>
              <Textarea
                value={expression}
                onChange={(e) => setExpression(e.target.value)}
                placeholder="CONCAT(orders.first_name, ' ', orders.last_name)"
                className="font-mono text-sm"
                rows={3}
              />
              <p className="text-xs text-muted-foreground">
                Use SQL syntax. Reference columns as{" "}
                <code className="bg-muted px-1 rounded">alias.column</code>
              </p>
            </div>

            {/* Data Type */}
            <div className="space-y-2">
              <Label>Result Type</Label>
              {isEditing ? (
                <p className="text-sm text-muted-foreground">{field?.data_type}</p>
              ) : (
                <Select value={dataType} onValueChange={setDataType}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {DATA_TYPE_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </div>

            {/* Format */}
            <div className="space-y-2">
              <Label>Format</Label>
              <Select value={format} onValueChange={setFormat}>
                <SelectTrigger>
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
            </div>

            {/* Toggles */}
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label>Dimension</Label>
                <p className="text-xs text-muted-foreground">Can be used for grouping</p>
              </div>
              <Switch checked={isDimension} onCheckedChange={setIsDimension} />
            </div>

            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label>Visible</Label>
                <p className="text-xs text-muted-foreground">Show in generated view</p>
              </div>
              <Switch checked={isVisible} onCheckedChange={setIsVisible} />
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

            {error && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
          </div>

          {/* Right column - Column reference */}
          <div className="border-l pl-4 overflow-hidden flex flex-col">
            <div className="mb-2">
              <Label className="text-sm font-medium flex items-center gap-2">
                <Info className="h-4 w-4" />
                Available Columns
              </Label>
              <p className="text-xs text-muted-foreground mt-1">
                Click to insert into expression
              </p>
            </div>

            {isLoadingColumns ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground py-4">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading columns...
              </div>
            ) : (
              <ScrollArea className="flex-1">
                <div className="space-y-4 pr-2">
                  {tableLinks.map((link) => (
                    <div key={link.id} className="space-y-2">
                      <h4 className="text-xs font-medium text-muted-foreground">
                        {link.alias}
                        <span className="ml-1 opacity-60">
                          ({link.table_identifier.split(".").pop()})
                        </span>
                      </h4>
                      <div className="flex flex-wrap gap-1">
                        {(columnsByTable[link.alias] || []).map((col) => (
                          <Badge
                            key={col.name}
                            variant="outline"
                            className="cursor-pointer hover:bg-accent text-xs font-mono"
                            onClick={() => insertColumnRef(link.alias, col.name)}
                          >
                            {col.name}
                          </Badge>
                        ))}
                        {(!columnsByTable[link.alias] ||
                          columnsByTable[link.alias].length === 0) && (
                          <span className="text-xs text-muted-foreground">
                            No columns loaded
                          </span>
                        )}
                      </div>
                    </div>
                  ))}

                  {/* Expression examples */}
                  <div className="space-y-2 mt-4 pt-4 border-t">
                    <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">
                      Examples
                    </h4>
                    <div className="space-y-1 text-xs font-mono text-muted-foreground">
                      <p>CONCAT(t.first, &apos; &apos;, t.last)</p>
                      <p>t.price * t.quantity</p>
                      <p>COALESCE(t.nickname, t.name)</p>
                      <p>UPPER(t.email)</p>
                      <p>DATE_TRUNC(&apos;month&apos;, t.date)</p>
                    </div>
                  </div>
                </div>
              </ScrollArea>
            )}
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isSaving}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!isValid || isSaving}>
            {isSaving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            {isEditing ? "Save Changes" : "Add Computed Field"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
