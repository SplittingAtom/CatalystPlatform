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
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Box,
  MoreVertical,
  Trash2,
  Columns,
  BarChart3,
  Table2,
} from "lucide-react"
import type { EntityNodeData } from "@/types/domain-modeling"
import { cn } from "@/lib/utils"

// Entity icon map
const entityIcons: Record<string, React.ElementType> = {
  box: Box,
  table: Table2,
  chart: BarChart3,
}

interface EntityNodeProps {
  data: EntityNodeData
  selected?: boolean
}

function EntityNodeComponent({ data }: EntityNodeProps) {
  const { entity, isSelected, onSelect, onDelete } = data

  const IconComponent = entity.icon
    ? entityIcons[entity.icon] || Box
    : Box

  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation()
    onSelect(entity.id)
  }

  const handleDoubleClick = (e: React.MouseEvent) => {
    e.stopPropagation()
    // TODO: Open full entity editor modal
  }

  const borderColor = entity.color || "#7aa2f7"

  return (
    <>
      {/* Connection handles */}
      <Handle
        type="target"
        position={Position.Left}
        className="!w-3 !h-3 !bg-primary !border-2 !border-background"
      />
      <Handle
        type="source"
        position={Position.Right}
        className="!w-3 !h-3 !bg-primary !border-2 !border-background"
      />

      <Card
        className={cn(
          "min-w-[180px] cursor-pointer transition-all",
          "hover:shadow-md",
          isSelected && "ring-2 ring-primary ring-offset-2"
        )}
        style={{
          borderTopColor: borderColor,
          borderTopWidth: "3px",
        }}
        onClick={handleClick}
        onDoubleClick={handleDoubleClick}
      >
        <div className="p-3">
          {/* Header */}
          <div className="flex items-start justify-between mb-2">
            <div className="flex items-center gap-2">
              <div
                className="p-1.5 rounded"
                style={{ backgroundColor: `${borderColor}20` }}
              >
                <IconComponent
                  className="h-4 w-4"
                  style={{ color: borderColor }}
                />
              </div>
              <div>
                <h3 className="font-medium text-sm leading-tight">
                  {entity.display_name}
                </h3>
                <p className="text-xs text-muted-foreground">{entity.name}</p>
              </div>
            </div>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  onClick={(e) => e.stopPropagation()}
                  aria-label="Entity actions"
                >
                  <MoreVertical className="h-3 w-3" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  className="text-destructive focus:text-destructive"
                  onClick={(e) => {
                    e.stopPropagation()
                    onDelete(entity.id)
                  }}
                >
                  <Trash2 className="h-4 w-4 mr-2" />
                  Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {/* Stats */}
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Badge variant="secondary" className="text-xs px-1.5 py-0">
              <Table2 className="h-3 w-3 mr-1" />
              {entity.table_link_count || 0}
            </Badge>
            <Badge variant="secondary" className="text-xs px-1.5 py-0">
              <Columns className="h-3 w-3 mr-1" />
              {entity.field_count || 0}
            </Badge>
            <Badge variant="secondary" className="text-xs px-1.5 py-0">
              <BarChart3 className="h-3 w-3 mr-1" />
              {entity.metric_count || 0}
            </Badge>
          </div>
        </div>
      </Card>
    </>
  )
}

export const EntityNode = memo(EntityNodeComponent)
