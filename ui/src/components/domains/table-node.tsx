"use client"

import { memo } from "react"
import { Handle, Position } from "@xyflow/react"
import { Card } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Table2, MoreVertical, Trash2, Key, Columns, AlertTriangle, ArrowRight, Pencil } from "lucide-react"
import type { TableNodeData, TableRole, JoinType } from "@/types/domain-modeling"
import { cn } from "@/lib/utils"

const ROLE_COLORS: Record<TableRole, string> = {
  primary: "bg-blue-500/10 text-blue-600 border-blue-500/20",
  dimension: "bg-green-500/10 text-green-600 border-green-500/20",
  fact: "bg-purple-500/10 text-purple-600 border-purple-500/20",
  bridge: "bg-orange-500/10 text-orange-600 border-orange-500/20",
}

const JOIN_TYPE_COLORS: Record<JoinType, string> = {
  inner: "bg-blue-500 text-white",
  left: "bg-green-500 text-white",
  right: "bg-amber-500 text-white",
  full: "bg-purple-500 text-white",
}

const JOIN_TYPE_LABELS: Record<JoinType, string> = {
  inner: "INNER",
  left: "LEFT",
  right: "RIGHT",
  full: "FULL",
}

interface TableNodeProps {
  data: TableNodeData
  selected?: boolean
}

function TableNodeComponent({ data }: TableNodeProps) {
  const {
    tableLink,
    entityColor,
    columns,
    isSelected,
    hasNoRelationships,
    outgoingJoins,
    onSelect,
    onDelete,
    onEditRelationship,
    onDeleteRelationship,
  } = data

  // Extract table name from identifier
  const tableName =
    tableLink.table_identifier.split(".").pop() || tableLink.table_identifier

  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation()
    onSelect(tableLink.id)
  }

  return (
    <>
      {/* Left handle: for entity-to-table connection */}
      <Handle
        type="target"
        position={Position.Left}
        id="entity"
        className="!w-2.5 !h-2.5 !border-2 !border-background"
        style={{ background: entityColor }}
      />

      <Card
        className={cn(
          "min-w-[160px] max-w-[200px] cursor-pointer transition-all",
          "hover:shadow-md border-l-2",
          isSelected && "ring-2 ring-primary ring-offset-1",
          hasNoRelationships && "ring-1 ring-amber-500/50"
        )}
        style={{ borderLeftColor: hasNoRelationships ? "#f59e0b" : entityColor }}
        onClick={handleClick}
      >
        <div className="p-2">
          {/* Header */}
          <div className="flex items-start justify-between mb-1.5">
            <div className="flex items-center gap-1.5 min-w-0">
              <Table2 className="h-3.5 w-3.5 text-muted-foreground flex-shrink-0" />
              <div className="min-w-0">
                <h4 className="font-medium text-xs leading-tight truncate">
                  {tableLink.alias}
                </h4>
                <p className="text-[10px] text-muted-foreground truncate">
                  {tableName}
                </p>
              </div>
            </div>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-5 w-5 flex-shrink-0"
                  onClick={(e) => e.stopPropagation()}
                  aria-label="Table actions"
                >
                  <MoreVertical className="h-3 w-3" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  className="text-destructive focus:text-destructive"
                  onClick={(e) => {
                    e.stopPropagation()
                    onDelete(tableLink.id)
                  }}
                >
                  <Trash2 className="h-4 w-4 mr-2" />
                  Unlink Table
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {/* Stats row */}
          <div className="flex items-center gap-1.5 flex-wrap">
            <Badge
              variant="outline"
              className={cn("text-[10px] px-1.5 py-0", ROLE_COLORS[tableLink.role])}
            >
              {tableLink.role}
            </Badge>
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
              <Columns className="h-2.5 w-2.5 mr-0.5" />
              {columns.length}
            </Badge>
            {tableLink.primary_key.length > 0 && (
              <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                <Key className="h-2.5 w-2.5 mr-0.5" />
                {tableLink.primary_key.length}
              </Badge>
            )}
            {hasNoRelationships && (
              <Badge
                variant="outline"
                className="text-[10px] px-1.5 py-0 bg-amber-500/10 text-amber-600 border-amber-500/30"
                title="No join defined - will result in CROSS JOIN"
              >
                <AlertTriangle className="h-2.5 w-2.5 mr-0.5" />
                No Join
              </Badge>
            )}
          </div>

          {/* Inline joins list */}
          {outgoingJoins.length > 0 && (
            <div className="mt-2 pt-2 border-t border-border/50 space-y-1">
              {outgoingJoins.map((join) => (
                <div
                  key={join.relationship.id}
                  className="group flex items-center justify-between gap-1 text-[10px] hover:bg-muted/50 rounded px-1 py-0.5 cursor-pointer"
                  onClick={(e) => {
                    e.stopPropagation()
                    onEditRelationship(join.relationship.id)
                  }}
                >
                  <div className="flex items-center gap-1 min-w-0">
                    <ArrowRight className="h-2.5 w-2.5 text-muted-foreground flex-shrink-0" />
                    <span className="truncate text-muted-foreground">{join.targetAlias}</span>
                    <Badge
                      variant="outline"
                      className={cn(
                        "text-[8px] px-1 py-0 font-bold",
                        JOIN_TYPE_COLORS[join.relationship.join_type]
                      )}
                    >
                      {JOIN_TYPE_LABELS[join.relationship.join_type]}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-4 w-4"
                      onClick={(e) => {
                        e.stopPropagation()
                        onEditRelationship(join.relationship.id)
                      }}
                      aria-label="Edit relationship"
                    >
                      <Pencil className="h-2.5 w-2.5" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-4 w-4 text-destructive hover:text-destructive"
                      onClick={(e) => {
                        e.stopPropagation()
                        onDeleteRelationship(join.relationship.id)
                      }}
                      aria-label="Delete relationship"
                    >
                      <Trash2 className="h-2.5 w-2.5" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </Card>
    </>
  )
}

export const TableNode = memo(TableNodeComponent)
