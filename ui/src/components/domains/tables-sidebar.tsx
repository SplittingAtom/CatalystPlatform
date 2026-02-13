"use client"

import { useState, useMemo } from "react"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import {
  Search,
  Plus,
  Table2,
  ChevronRight,
  ChevronDown,
  Database,
  GripVertical,
} from "lucide-react"
import type { TableInfo } from "@/types/domain-modeling"
import { cn } from "@/lib/utils"

interface TablesSidebarProps {
  tables: TableInfo[]
  catalog: string
  onAddEntity: () => void
}

export function TablesSidebar({
  tables,
  catalog,
  onAddEntity,
}: TablesSidebarProps) {
  const [search, setSearch] = useState("")
  const [expandedNamespaces, setExpandedNamespaces] = useState<Set<string>>(
    new Set()
  )

  // Group tables by namespace
  const groupedTables = useMemo(() => {
    const filtered = tables.filter(
      (table) =>
        search === "" ||
        table.name.toLowerCase().includes(search.toLowerCase()) ||
        table.namespace.toLowerCase().includes(search.toLowerCase())
    )

    return filtered.reduce((acc, table) => {
      if (!acc[table.namespace]) {
        acc[table.namespace] = []
      }
      acc[table.namespace].push(table)
      return acc
    }, {} as Record<string, TableInfo[]>)
  }, [tables, search])

  const namespaces = Object.keys(groupedTables).sort()

  const toggleNamespace = (namespace: string) => {
    setExpandedNamespaces((prev) => {
      const next = new Set(prev)
      if (next.has(namespace)) {
        next.delete(namespace)
      } else {
        next.add(namespace)
      }
      return next
    })
  }

  // Expand all namespaces when searching
  useMemo(() => {
    if (search) {
      setExpandedNamespaces(new Set(namespaces))
    }
  }, [search, namespaces])

  return (
    <div className="w-64 h-full border-r flex flex-col bg-background">
      {/* Header */}
      <div className="p-3 border-b">
        <div className="flex items-center gap-2 mb-3">
          <Database className="h-4 w-4 text-muted-foreground" />
          <span className="text-sm font-medium">Tables</span>
          <span className="text-xs text-muted-foreground ml-auto">
            {tables.length}
          </span>
        </div>
        <div className="relative">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
          <Input
            placeholder="Search tables..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-8 h-8 text-sm"
          />
        </div>
      </div>

      {/* Tables list */}
      <ScrollArea className="flex-1">
        <div className="p-2">
          {namespaces.length === 0 ? (
            <div className="text-center py-8 text-sm text-muted-foreground">
              {search ? "No tables found" : "No tables available"}
            </div>
          ) : (
            namespaces.map((namespace) => (
              <Collapsible
                key={namespace}
                open={expandedNamespaces.has(namespace)}
                onOpenChange={() => toggleNamespace(namespace)}
              >
                <CollapsibleTrigger className="flex items-center gap-2 w-full px-2 py-1.5 rounded hover:bg-muted text-sm">
                  {expandedNamespaces.has(namespace) ? (
                    <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                  )}
                  <span className="font-medium">{namespace}</span>
                  <span className="text-xs text-muted-foreground ml-auto">
                    {groupedTables[namespace].length}
                  </span>
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <div className="ml-4 pl-2 border-l">
                    {groupedTables[namespace].map((table) => (
                      <TableItem key={table.identifier} table={table} />
                    ))}
                  </div>
                </CollapsibleContent>
              </Collapsible>
            ))
          )}
        </div>
      </ScrollArea>

      {/* Add Entity button */}
      <div className="p-3 border-t">
        <Button
          variant="outline"
          size="sm"
          className="w-full"
          onClick={onAddEntity}
        >
          <Plus className="h-4 w-4 mr-2" />
          Add Entity
        </Button>
      </div>
    </div>
  )
}

interface TableItemProps {
  table: TableInfo
}

function TableItem({ table }: TableItemProps) {
  const handleDragStart = (e: React.DragEvent) => {
    console.log("Drag start - table:", table)
    e.dataTransfer.setData("application/table", JSON.stringify(table))
    e.dataTransfer.effectAllowed = "copy"
  }

  return (
    <div
      draggable
      onDragStart={handleDragStart}
      className={cn(
        "flex items-center gap-2 px-2 py-1.5 rounded text-sm",
        "cursor-grab hover:bg-muted active:cursor-grabbing",
        "group"
      )}
    >
      <GripVertical className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 transition-opacity" />
      <Table2 className="h-3.5 w-3.5 text-muted-foreground flex-shrink-0" />
      <span className="truncate flex-1">{table.name}</span>
      <span className="text-xs text-muted-foreground">
        {table.column_count}
      </span>
    </div>
  )
}
