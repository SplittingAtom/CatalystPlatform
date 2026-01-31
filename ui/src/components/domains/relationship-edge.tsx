"use client"

import { memo } from "react"
import {
  BaseEdge,
  getSmoothStepPath,
  type EdgeProps,
} from "@xyflow/react"
import type { Relationship, JoinType } from "@/types/domain-modeling"
import { cn } from "@/lib/utils"

const JOIN_TYPE_COLORS: Record<JoinType, string> = {
  inner: "#3b82f6", // blue-500
  left: "#22c55e", // green-500
  right: "#f59e0b", // amber-500
  full: "#a855f7", // purple-500
}

// Custom edge data interface
interface RelationshipEdgeDataInternal extends Record<string, unknown> {
  relationship: Relationship
  sourceAlias: string
  targetAlias: string
  onEdit: (id: string) => void
  onDelete: (id: string) => void
}

function RelationshipEdgeComponent(props: EdgeProps) {
  const {
    id,
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    data,
    selected,
  } = props

  // Type assertion for data
  const edgeData = data as RelationshipEdgeDataInternal | undefined
  if (!edgeData) return null

  const { relationship } = edgeData

  const [edgePath] = getSmoothStepPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    borderRadius: 8,
  })

  const joinColor = JOIN_TYPE_COLORS[relationship.join_type]

  return (
    <BaseEdge
      id={id}
      path={edgePath}
      className={cn(
        "transition-all",
        selected ? "stroke-[3px]" : "stroke-[2px]"
      )}
      style={{
        stroke: selected ? "hsl(var(--primary))" : joinColor,
      }}
    />
  )
}

export const RelationshipEdge = memo(RelationshipEdgeComponent)
