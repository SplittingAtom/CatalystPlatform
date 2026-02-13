"use client"

import { memo } from "react"
import { Handle, Position } from "@xyflow/react"
import { Card } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Table2, X, Columns } from "lucide-react"
import type { TableInfo } from "@/types/domain-modeling"
import { cn } from "@/lib/utils"

export interface DroppedTableNodeData extends Record<string, unknown> {
  table: TableInfo
  onDelete: (nodeId: string) => void
}

interface DroppedTableNodeProps {
  id: string
  data: DroppedTableNodeData
  selected?: boolean
}

function DroppedTableNodeComponent({ id, data, selected }: DroppedTableNodeProps) {
  const { table, onDelete } = data

  // Extract table name from identifier
  const tableName = table.name || table.identifier.split(".").pop() || table.identifier

  return (
    <>
      {/* Connection handle - target only (entities connect TO tables) */}
      <Handle
        type="target"
        position={Position.Left}
        className="!w-3 !h-3 !bg-amber-500 !border-2 !border-background"
      />

      <Card
        className={cn(
          "min-w-[140px] max-w-[180px] transition-all",
          "hover:shadow-md border-dashed border-2 border-amber-500/50",
          "bg-amber-500/5",
          selected && "ring-2 ring-amber-500 ring-offset-1"
        )}
      >
        <div className="p-2">
          {/* Header */}
          <div className="flex items-start justify-between mb-1">
            <div className="flex items-center gap-1.5 min-w-0">
              <Table2 className="h-3.5 w-3.5 text-amber-600 flex-shrink-0" />
              <div className="min-w-0">
                <h4 className="font-medium text-xs leading-tight truncate">
                  {tableName}
                </h4>
                <p className="text-[10px] text-muted-foreground truncate">
                  {table.namespace}
                </p>
              </div>
            </div>

            <Button
              variant="ghost"
              size="icon"
              className="h-5 w-5 flex-shrink-0 hover:bg-destructive/10"
              onClick={(e) => {
                e.stopPropagation()
                onDelete(id)
              }}
              aria-label="Remove table"
            >
              <X className="h-3 w-3" />
            </Button>
          </div>

          {/* Stats */}
          <div className="flex items-center gap-1.5">
            <Badge variant="outline" className="text-[10px] px-1.5 py-0 border-amber-500/30 text-amber-600">
              unlinked
            </Badge>
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
              <Columns className="h-2.5 w-2.5 mr-0.5" />
              {table.column_count}
            </Badge>
          </div>
        </div>
      </Card>
    </>
  )
}

export const DroppedTableNode = memo(DroppedTableNodeComponent)
