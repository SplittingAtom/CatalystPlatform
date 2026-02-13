"use client"

import { useState, useEffect } from "react"
import { Loader2, Key, AlertCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Badge } from "@/components/ui/badge"
import { getTableColumns } from "@/lib/domain-modeling-api"
import type { TableInfo, TableRole, TableLinkCreate, TableColumn } from "@/types/domain-modeling"

interface LinkTableDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  table: TableInfo | null
  entityId: string
  entityName: string
  onLink: (data: TableLinkCreate) => Promise<void>
}

const TABLE_ROLES: { value: TableRole; label: string; description: string }[] = [
  { value: "primary", label: "Primary", description: "Main table for the entity" },
  { value: "dimension", label: "Dimension", description: "Reference/lookup data" },
  { value: "fact", label: "Fact", description: "Transactional/event data" },
  { value: "bridge", label: "Bridge", description: "Many-to-many relationship" },
]

export function LinkTableDialog({
  open,
  onOpenChange,
  table,
  entityId,
  entityName,
  onLink,
}: LinkTableDialogProps) {
  const [alias, setAlias] = useState("")
  const [role, setRole] = useState<TableRole>("dimension")
  const [primaryKey, setPrimaryKey] = useState<string[]>([])
  const [columns, setColumns] = useState<TableColumn[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [isLoadingColumns, setIsLoadingColumns] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Reset form and fetch columns when dialog opens with a table
  useEffect(() => {
    if (open && table) {
      // Default alias from table name
      setAlias(table.name)
      setRole("dimension")
      setPrimaryKey([])
      setError(null)
      setColumns([])

      // Fetch table columns
      fetchColumns(table.identifier)
    }
  }, [open, table])

  const fetchColumns = async (tableIdentifier: string) => {
    setIsLoadingColumns(true)
    try {
      const result = await getTableColumns(tableIdentifier)
      setColumns(result.columns)

      // Auto-detect primary key candidates
      const pkCandidates = result.columns
        .filter((col) => {
          const name = col.name.toLowerCase()
          return (
            name === "id" ||
            name.endsWith("_id") ||
            name.endsWith("_key") ||
            name.endsWith("_pk")
          )
        })
        .map((col) => col.name)

      // If we found exactly one candidate, auto-select it
      if (pkCandidates.length === 1) {
        setPrimaryKey(pkCandidates)
      }
    } catch (err) {
      console.error("Failed to fetch table columns:", err)
      setError("Failed to load table columns. You can still link the table.")
    } finally {
      setIsLoadingColumns(false)
    }
  }

  const handleAliasChange = (value: string) => {
    // Auto-format: lowercase, replace spaces with underscores
    const formatted = value
      .toLowerCase()
      .replace(/\s+/g, "_")
      .replace(/[^a-z0-9_]/g, "")
    setAlias(formatted)
  }

  const togglePrimaryKey = (columnName: string) => {
    setPrimaryKey((prev) =>
      prev.includes(columnName)
        ? prev.filter((c) => c !== columnName)
        : [...prev, columnName]
    )
  }

  const handleLink = async () => {
    if (!table) return

    if (!alias.trim()) {
      setError("Alias is required")
      return
    }

    // Validate alias format
    const aliasPattern = /^[a-z][a-z0-9_]*$/
    if (!aliasPattern.test(alias)) {
      setError(
        "Alias must start with a letter and contain only lowercase letters, numbers, and underscores"
      )
      return
    }

    setIsLoading(true)
    setError(null)

    try {
      await onLink({
        table_identifier: table.identifier,
        alias: alias.trim(),
        role,
        primary_key: primaryKey.length > 0 ? primaryKey : undefined,
      })
      onOpenChange(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to link table")
    } finally {
      setIsLoading(false)
    }
  }

  const isValid = alias.trim() && /^[a-z][a-z0-9_]*$/.test(alias)

  // Check if a column is a primary key candidate
  const isPkCandidate = (columnName: string) => {
    const name = columnName.toLowerCase()
    return (
      name === "id" ||
      name.endsWith("_id") ||
      name.endsWith("_key") ||
      name.endsWith("_pk")
    )
  }

  if (!table) return null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle>Link Table to {entityName}</DialogTitle>
          <DialogDescription>
            Configure how <strong>{table.name}</strong> will be linked to this
            entity.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          {/* Table info */}
          <div className="p-3 bg-muted rounded-md text-sm">
            <p className="font-medium">{table.identifier}</p>
            <p className="text-muted-foreground">
              {table.column_count} columns
              {table.row_count != null && ` • ${table.row_count.toLocaleString()} rows`}
            </p>
          </div>

          {/* Alias */}
          <div className="grid gap-2">
            <Label htmlFor="alias">Alias</Label>
            <Input
              id="alias"
              placeholder="customers"
              value={alias}
              onChange={(e) => handleAliasChange(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              A short name for this table in the entity context
            </p>
          </div>

          {/* Role */}
          <div className="grid gap-2">
            <Label htmlFor="role">Role</Label>
            <Select value={role} onValueChange={(v) => setRole(v as TableRole)}>
              <SelectTrigger id="role">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {TABLE_ROLES.map((r) => (
                  <SelectItem key={r.value} value={r.value}>
                    <div className="flex flex-col items-start">
                      <span>{r.label}</span>
                      <span className="text-xs text-muted-foreground">
                        {r.description}
                      </span>
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Primary Key Selection */}
          <div className="grid gap-2">
            <div className="flex items-center gap-2">
              <Key className="h-4 w-4" />
              <Label>Primary Key Columns</Label>
            </div>
            {isLoadingColumns ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground p-3 border rounded-md">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading columns...
              </div>
            ) : columns.length > 0 ? (
              <ScrollArea className="h-[160px] border rounded-md p-2">
                <div className="space-y-2">
                  {columns.map((column) => (
                    <div
                      key={column.name}
                      className="flex items-center gap-2 p-1.5 hover:bg-muted rounded"
                    >
                      <Checkbox
                        id={`pk-${column.name}`}
                        checked={primaryKey.includes(column.name)}
                        onCheckedChange={() => togglePrimaryKey(column.name)}
                      />
                      <label
                        htmlFor={`pk-${column.name}`}
                        className="flex-1 flex items-center gap-2 text-sm cursor-pointer"
                      >
                        <span className="font-mono">{column.name}</span>
                        <span className="text-xs text-muted-foreground">
                          {column.type}
                        </span>
                        {isPkCandidate(column.name) && (
                          <Badge variant="outline" className="text-[10px] px-1 py-0">
                            likely PK
                          </Badge>
                        )}
                      </label>
                    </div>
                  ))}
                </div>
              </ScrollArea>
            ) : (
              <p className="text-sm text-muted-foreground p-3 border rounded-md">
                No columns available. You can add primary key columns later.
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              Select columns that uniquely identify rows in this table
            </p>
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
          <Button onClick={handleLink} disabled={isLoading || !isValid}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Link Table
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
