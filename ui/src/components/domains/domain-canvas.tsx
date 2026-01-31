"use client"

import { useCallback, useMemo, useEffect, useRef, useState } from "react"
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  type OnNodesChange,
  type OnConnect,
  type Connection,
  BackgroundVariant,
  useReactFlow,
  type Node,
  type Edge,
} from "@xyflow/react"
import "@xyflow/react/dist/style.css"
import { EntityNode } from "./entity-node"
import { TableNode } from "./table-node"
import { DroppedTableNode, type DroppedTableNodeData } from "./dropped-table-node"
import type {
  Entity,
  TableLink,
  Relationship,
  TableColumn,
  TableInfo,
  OutgoingJoin,
  JoinType,
} from "@/types/domain-modeling"

// Internal data types that extend Record<string, unknown>
interface EntityNodeDataInternal extends Record<string, unknown> {
  entity: Entity
  isSelected: boolean
  onSelect: (id: string | null) => void
  onDelete: (id: string) => void
}

interface TableNodeDataInternal extends Record<string, unknown> {
  tableLink: TableLink
  entityId: string
  entityColor: string
  columns: TableColumn[]
  isSelected: boolean
  hasNoRelationships: boolean // true if table has no joins (would cause CROSS JOIN)
  outgoingJoins: OutgoingJoin[] // joins where this table is the source
  onSelect: (id: string | null) => void
  onDelete: (id: string) => void
  onEditRelationship: (relationshipId: string) => void
  onDeleteRelationship: (relationshipId: string) => void
}

// Track dropped tables on canvas (not yet linked)
interface DroppedTable {
  id: string
  table: TableInfo
  position: { x: number; y: number }
}

interface DomainCanvasProps {
  entities: Entity[]
  tableLinks: Record<string, TableLink[]>
  relationships: Record<string, Relationship[]>
  tableColumns: Record<string, TableColumn[]>
  selectedEntityId: string | null
  selectedTableLinkId: string | null
  onSelectEntity: (id: string | null) => void
  onSelectTableLink: (id: string | null) => void
  onUpdateEntityPosition: (entityId: string, x: number, y: number) => void
  onUpdateTableLinkPosition?: (entityId: string, tableLinkId: string, x: number, y: number) => void
  onDeleteEntity: (entityId: string) => void
  onDeleteTableLink: (entityId: string, tableLinkId: string) => void
  onTableDrop: (table: TableInfo, entityId: string, position: { x: number; y: number }) => void
  onEditRelationship: (entityId: string, relationshipId: string) => void
  onDeleteRelationship: (entityId: string, relationshipId: string) => void
}

// Define custom node types
const nodeTypes = {
  entity: EntityNode,
  table: TableNode,
  droppedTable: DroppedTableNode,
}

// Define custom edge types (none currently - using default edges)
const edgeTypes = {}

// Join type colors for edge coloring
const JOIN_TYPE_COLORS: Record<JoinType, string> = {
  inner: "#3b82f6", // blue-500
  left: "#22c55e", // green-500
  right: "#f59e0b", // amber-500
  full: "#a855f7", // purple-500
}

export function DomainCanvas({
  entities,
  tableLinks,
  relationships,
  tableColumns,
  selectedEntityId,
  selectedTableLinkId,
  onSelectEntity,
  onSelectTableLink,
  onUpdateEntityPosition,
  onUpdateTableLinkPosition,
  onDeleteEntity,
  onDeleteTableLink,
  onTableDrop,
  onEditRelationship,
  onDeleteRelationship,
}: DomainCanvasProps) {
  const reactFlowWrapper = useRef<HTMLDivElement>(null)
  const { screenToFlowPosition } = useReactFlow()

  // Track unlinked tables dropped on canvas
  const [droppedTables, setDroppedTables] = useState<DroppedTable[]>([])

  // Remove a dropped table from canvas
  const handleDeleteDroppedTable = useCallback((nodeId: string) => {
    setDroppedTables(prev => prev.filter(dt => dt.id !== nodeId))
  }, [])

  // Build nodes from entities, table links, and dropped tables
  const buildNodes = useCallback((): Node[] => {
    const nodes: Node[] = []

    entities.forEach((entity) => {
      // Add entity node
      const entityData: EntityNodeDataInternal = {
        entity,
        isSelected: entity.id === selectedEntityId,
        onSelect: onSelectEntity,
        onDelete: onDeleteEntity,
      }
      nodes.push({
        id: entity.id,
        type: "entity",
        position: { x: entity.position_x, y: entity.position_y },
        data: entityData,
      })

      // Add table link nodes for this entity (positioned to the right of entity)
      const entityTableLinks = tableLinks[entity.id] || []
      const entityRelationships = relationships[entity.id] || []

      // Build set of table IDs that have at least one relationship
      const tablesWithRelationships = new Set<string>()
      entityRelationships.forEach((rel) => {
        tablesWithRelationships.add(rel.source_table_id)
        tablesWithRelationships.add(rel.target_table_id)
      })

      entityTableLinks.forEach((link, index) => {
        const columns = tableColumns[link.table_identifier] || []
        const hasNoRelationships = entityTableLinks.length >= 2 && !tablesWithRelationships.has(link.id)

        // Build outgoing joins for this table (where this table is the source)
        const outgoingJoins: OutgoingJoin[] = entityRelationships
          .filter((rel) => rel.source_table_id === link.id)
          .map((rel) => {
            const targetLink = entityTableLinks.find((l) => l.id === rel.target_table_id)
            return {
              relationship: rel,
              targetAlias: targetLink?.alias || "Unknown",
              targetRole: targetLink?.role || "dimension",
            }
          })

        const tableData: TableNodeDataInternal = {
          tableLink: link,
          entityId: entity.id,
          entityColor: entity.color || "#7aa2f7",
          columns,
          isSelected: link.id === selectedTableLinkId,
          hasNoRelationships,
          outgoingJoins,
          onSelect: onSelectTableLink,
          onDelete: (tableLinkId: string) => onDeleteTableLink(entity.id, tableLinkId),
          onEditRelationship: (relationshipId: string) => onEditRelationship(entity.id, relationshipId),
          onDeleteRelationship: (relationshipId: string) => onDeleteRelationship(entity.id, relationshipId),
        }

        // Position tables to the right of the entity, stacked vertically
        // Use stored position if available, otherwise calculate default position
        const defaultX = entity.position_x + 280
        const defaultY = entity.position_y + (index * 80)
        const posX = link.position_x !== 0 ? link.position_x : defaultX
        const posY = link.position_y !== 0 ? link.position_y : defaultY

        nodes.push({
          id: `table-${link.id}`,
          type: "table",
          position: { x: posX, y: posY },
          data: tableData,
        })
      })
    })

    // Add dropped (unlinked) table nodes
    droppedTables.forEach((dt) => {
      const droppedData: DroppedTableNodeData = {
        table: dt.table,
        onDelete: handleDeleteDroppedTable,
      }
      nodes.push({
        id: dt.id,
        type: "droppedTable",
        position: dt.position,
        data: droppedData,
      })
    })

    return nodes
  }, [
    entities,
    tableLinks,
    tableColumns,
    relationships,
    droppedTables,
    selectedEntityId,
    selectedTableLinkId,
    onSelectEntity,
    onSelectTableLink,
    onDeleteEntity,
    onDeleteTableLink,
    handleDeleteDroppedTable,
  ])

  // Build edges from entity-to-table links and table-to-table relationships
  const buildEdges = useCallback((): Edge[] => {
    const edges: Edge[] = []

    entities.forEach((entity) => {
      const entityRelationships = relationships[entity.id] || []
      const entityTableLinks = tableLinks[entity.id] || []

      // Build set of table IDs that have at least one relationship
      const tablesWithRelationships = new Set<string>()
      entityRelationships.forEach((rel) => {
        tablesWithRelationships.add(rel.source_table_id)
        tablesWithRelationships.add(rel.target_table_id)
      })

      // Add edges from entity to its linked tables
      // Color by join type if table has outgoing joins, warning if no joins, entity color otherwise
      entityTableLinks.forEach((link) => {
        const hasRelationship = tablesWithRelationships.has(link.id)
        const needsWarning = entityTableLinks.length >= 2 && !hasRelationship

        // Find outgoing relationships from this table to determine edge color
        const outgoingRels = entityRelationships.filter((rel) => rel.source_table_id === link.id)

        let edgeColor: string
        if (needsWarning) {
          edgeColor = "#f59e0b" // amber-500 for warning
        } else if (outgoingRels.length > 0) {
          // Use the first outgoing join's type color
          edgeColor = JOIN_TYPE_COLORS[outgoingRels[0].join_type]
        } else {
          // No outgoing joins (dimension table) - use entity color
          edgeColor = entity.color || "#7aa2f7"
        }

        edges.push({
          id: `link-${entity.id}-${link.id}`,
          source: entity.id,
          target: `table-${link.id}`,
          targetHandle: "entity",
          type: "default",
          style: {
            stroke: edgeColor,
            strokeWidth: 2,
            strokeDasharray: needsWarning ? "5,5" : undefined, // dashed for warning
          },
          animated: needsWarning, // animate to draw attention
          label: needsWarning ? "⚠️ No join" : undefined,
          labelStyle: needsWarning ? { fontSize: 10, fill: "#f59e0b" } : undefined,
        })
      })

    })

    return edges
  }, [entities, relationships, tableLinks, onEditRelationship, onDeleteRelationship])

  const initialNodes = useMemo(() => buildNodes(), [buildNodes])
  const initialEdges = useMemo(() => buildEdges(), [buildEdges])

  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialEdges)

  // Update nodes and edges when data changes
  useEffect(() => {
    setNodes(buildNodes())
  }, [buildNodes, setNodes])

  useEffect(() => {
    setEdges(buildEdges())
  }, [buildEdges, setEdges])

  // Handle node position changes
  const handleNodesChange: OnNodesChange = useCallback(
    (changes) => {
      onNodesChange(changes)

      // Update position in backend when drag ends
      changes.forEach((change) => {
        if (
          change.type === "position" &&
          "dragging" in change &&
          change.dragging === false &&
          "position" in change &&
          change.position
        ) {
          // Handle entity node position updates
          if (!change.id.startsWith("table-") && !change.id.startsWith("dropped-")) {
            onUpdateEntityPosition(change.id, change.position.x, change.position.y)
          }

          // Handle linked table position updates
          if (change.id.startsWith("table-") && onUpdateTableLinkPosition) {
            const tableLinkId = change.id.replace("table-", "")
            // Find which entity this table belongs to
            for (const [entityId, links] of Object.entries(tableLinks)) {
              if (links.some(l => l.id === tableLinkId)) {
                onUpdateTableLinkPosition(entityId, tableLinkId, change.position.x, change.position.y)
                break
              }
            }
          }

          // Update dropped table positions in local state
          if (change.id.startsWith("dropped-")) {
            setDroppedTables(prev =>
              prev.map(dt =>
                dt.id === change.id
                  ? { ...dt, position: change.position! }
                  : dt
              )
            )
          }
        }
      })
    },
    [onNodesChange, onUpdateEntityPosition, onUpdateTableLinkPosition, tableLinks]
  )

  // Handle connection from entity to dropped table
  const handleConnect: OnConnect = useCallback(
    (connection: Connection) => {
      const { source, target } = connection
      if (!source || !target) return

      // Check if connecting entity to dropped table
      if (target.startsWith("dropped-")) {
        // Find the entity
        const entity = entities.find(e => e.id === source)
        if (!entity) return

        // Find the dropped table
        const droppedTable = droppedTables.find(dt => dt.id === target)
        if (!droppedTable) return

        // Trigger the link dialog
        onTableDrop(droppedTable.table, entity.id, droppedTable.position)

        // Remove the dropped table from canvas (it will be re-added as linked)
        setDroppedTables(prev => prev.filter(dt => dt.id !== target))
      }
    },
    [entities, droppedTables, onTableDrop]
  )

  // Handle drag over for table dropping
  const handleDragOver = useCallback((event: React.DragEvent) => {
    event.preventDefault()
    event.dataTransfer.dropEffect = "copy"
  }, [])

  // Handle table drop onto canvas - creates unlinked table node
  const handleDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()

      const tableDataStr = event.dataTransfer.getData("application/table")
      if (!tableDataStr) return

      try {
        const tableData = JSON.parse(tableDataStr) as TableInfo

        // Get the drop position in flow coordinates
        const position = screenToFlowPosition({
          x: event.clientX,
          y: event.clientY,
        })

        // Create a new dropped table node
        const droppedId = `dropped-${Date.now()}`
        setDroppedTables(prev => [
          ...prev,
          {
            id: droppedId,
            table: tableData,
            position,
          }
        ])
      } catch (err) {
        console.error("Failed to parse dropped table data:", err)
      }
    },
    [screenToFlowPosition]
  )

  // Click on canvas background deselects everything
  const handlePaneClick = useCallback(() => {
    onSelectEntity(null)
    onSelectTableLink(null)
  }, [onSelectEntity, onSelectTableLink])

  return (
    <div ref={reactFlowWrapper} className="w-full h-full">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={handleNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={handleConnect}
        onPaneClick={handlePaneClick}
        onDragOver={handleDragOver}
        onDrop={handleDrop}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.1}
        maxZoom={2}
        defaultViewport={{ x: 0, y: 0, zoom: 1 }}
        proOptions={{ hideAttribution: true }}
        className="bg-muted/30"
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          className="bg-background"
        />
        <Controls
          showZoom
          showFitView
          showInteractive={false}
          className="bg-background border shadow-sm"
        />
        <MiniMap
          nodeColor={(node) => {
            if (node.type === "entity") {
              const data = node.data as EntityNodeDataInternal | undefined
              return data?.entity?.color || "#7aa2f7"
            }
            if (node.type === "table") {
              const data = node.data as TableNodeDataInternal | undefined
              return data?.entityColor || "#7aa2f7"
            }
            if (node.type === "droppedTable") {
              return "#f59e0b" // amber for unlinked
            }
            return "#7aa2f7"
          }}
          className="bg-background border shadow-sm"
          maskColor="rgba(0, 0, 0, 0.1)"
        />
      </ReactFlow>
    </div>
  )
}
