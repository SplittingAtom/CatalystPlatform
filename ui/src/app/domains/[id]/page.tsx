"use client"

import { useState, useEffect, useCallback } from "react"
import { useParams } from "next/navigation"
import { ReactFlowProvider } from "@xyflow/react"
import { ThemeProvider } from "@/components/theme-provider"
import { AuthProvider, useAuth } from "@/components/auth/auth-provider"
import { DomainCanvas } from "@/components/domains/domain-canvas"
import { TablesSidebar } from "@/components/domains/tables-sidebar"
import { EntityPanel } from "@/components/domains/entity-panel"
import { CreateEntityDialog } from "@/components/domains/create-entity-dialog"
import { LinkTableDialog } from "@/components/domains/link-table-dialog"
import { RelationshipEditor } from "@/components/domains/relationship-editor"
import { PublishDialog } from "@/components/domains/publish-dialog"
import {
  getDomain,
  listEntities,
  listTableLinks,
  listRelationships,
  createEntity,
  updateEntityPosition,
  deleteEntity,
  createTableLink,
  updateTableLink,
  deleteTableLink,
  createRelationship,
  updateRelationship,
  deleteRelationship,
  getAvailableTables,
  getTableColumns,
} from "@/lib/domain-modeling-api"
import type {
  Domain,
  Entity,
  EntityCreate,
  TableLink,
  TableLinkCreate,
  Relationship,
  RelationshipCreate,
  RelationshipUpdate,
  TableInfo,
  TableColumn,
} from "@/types/domain-modeling"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import {
  ArrowLeft,
  Network,
  Eye,
  Rocket,
  Loader2,
  AlertCircle,
  Link2,
} from "lucide-react"
import Link from "next/link"
import { Alert, AlertDescription } from "@/components/ui/alert"

function DomainCanvasPageContent() {
  const params = useParams()
  const { user, isLoading: authLoading } = useAuth()
  const domainId = params.id as string

  // Domain state
  const [domain, setDomain] = useState<Domain | null>(null)
  const [entities, setEntities] = useState<Entity[]>([])
  const [tableLinks, setTableLinks] = useState<Record<string, TableLink[]>>({})
  const [relationships, setRelationships] = useState<Record<string, Relationship[]>>({})
  const [tableColumns, setTableColumns] = useState<Record<string, TableColumn[]>>({})
  const [availableTables, setAvailableTables] = useState<TableInfo[]>([])

  // UI state
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null)
  const [selectedTableLinkId, setSelectedTableLinkId] = useState<string | null>(null)

  // Dialog state
  const [isCreateEntityDialogOpen, setIsCreateEntityDialogOpen] = useState(false)
  const [linkTableDialogState, setLinkTableDialogState] = useState<{
    open: boolean
    table: TableInfo | null
    entityId: string
    entityName: string
  }>({ open: false, table: null, entityId: "", entityName: "" })
  const [relationshipEditorState, setRelationshipEditorState] = useState<{
    open: boolean
    entityId: string
    relationship: Relationship | null
  }>({ open: false, entityId: "", relationship: null })
  const [isPublishDialogOpen, setIsPublishDialogOpen] = useState(false)

  // Load domain data
  const loadDomain = useCallback(async () => {
    if (!domainId) return

    setIsLoading(true)
    setError(null)

    try {
      const domainData = await getDomain(domainId)
      setDomain(domainData)

      // Load entities
      const entitiesData = await listEntities(domainId)
      setEntities(entitiesData)

      // Load table links and relationships for each entity
      const linksMap: Record<string, TableLink[]> = {}
      const relsMap: Record<string, Relationship[]> = {}
      const columnsToLoad: Set<string> = new Set()

      await Promise.all(
        entitiesData.map(async (entity) => {
          const [links, rels] = await Promise.all([
            listTableLinks(domainId, entity.id),
            listRelationships(domainId, entity.id),
          ])
          linksMap[entity.id] = links
          relsMap[entity.id] = rels

          // Track table identifiers to load columns for
          links.forEach((link) => columnsToLoad.add(link.table_identifier))
        })
      )
      setTableLinks(linksMap)
      setRelationships(relsMap)

      // Load columns for all linked tables
      const colsMap: Record<string, TableColumn[]> = {}
      await Promise.all(
        Array.from(columnsToLoad).map(async (tableId) => {
          try {
            const result = await getTableColumns(tableId)
            colsMap[tableId] = result.columns
          } catch (err) {
            console.error(`Failed to load columns for ${tableId}:`, err)
          }
        })
      )
      setTableColumns(colsMap)

      // Load available tables from catalog
      const tablesResponse = await getAvailableTables(domainData.catalog)
      setAvailableTables(tablesResponse.tables)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load domain")
    } finally {
      setIsLoading(false)
    }
  }, [domainId])

  useEffect(() => {
    if (!authLoading && user) {
      loadDomain()
    }
  }, [authLoading, user, loadDomain])

  // Load columns for a table identifier
  const loadTableColumns = useCallback(async (tableIdentifier: string) => {
    if (tableColumns[tableIdentifier]) return // Already loaded

    try {
      const result = await getTableColumns(tableIdentifier)
      setTableColumns((prev) => ({
        ...prev,
        [tableIdentifier]: result.columns,
      }))
    } catch (err) {
      console.error(`Failed to load columns for ${tableIdentifier}:`, err)
    }
  }, [tableColumns])

  // Entity operations
  const handleCreateEntity = async (data: EntityCreate) => {
    if (!domain) return

    try {
      const entity = await createEntity(domainId, data)
      setEntities((prev) => [...prev, entity])
      setTableLinks((prev) => ({ ...prev, [entity.id]: [] }))
      setRelationships((prev) => ({ ...prev, [entity.id]: [] }))
      setIsCreateEntityDialogOpen(false)
      setSelectedEntityId(entity.id)
    } catch (err) {
      throw err
    }
  }

  const handleUpdateEntityPosition = async (
    entityId: string,
    x: number,
    y: number
  ) => {
    try {
      await updateEntityPosition(domainId, entityId, { position_x: x, position_y: y })
      setEntities((prev) =>
        prev.map((e) =>
          e.id === entityId ? { ...e, position_x: x, position_y: y } : e
        )
      )
    } catch (err) {
      console.error("Failed to update entity position:", err)
    }
  }

  const handleUpdateTableLinkPosition = async (
    entityId: string,
    tableLinkId: string,
    x: number,
    y: number
  ) => {
    try {
      await updateTableLink(domainId, entityId, tableLinkId, { position_x: x, position_y: y })
      setTableLinks((prev) => ({
        ...prev,
        [entityId]: (prev[entityId] || []).map((link) =>
          link.id === tableLinkId ? { ...link, position_x: x, position_y: y } : link
        ),
      }))
    } catch (err) {
      console.error("Failed to update table link position:", err)
    }
  }

  const handleDeleteEntity = async (entityId: string) => {
    if (!confirm("Are you sure you want to delete this entity?")) {
      return
    }

    try {
      await deleteEntity(domainId, entityId)
      setEntities((prev) => prev.filter((e) => e.id !== entityId))
      setTableLinks((prev) => {
        const updated = { ...prev }
        delete updated[entityId]
        return updated
      })
      setRelationships((prev) => {
        const updated = { ...prev }
        delete updated[entityId]
        return updated
      })
      if (selectedEntityId === entityId) {
        setSelectedEntityId(null)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete entity")
    }
  }

  // Table link operations
  const handleTableDrop = (
    table: TableInfo,
    entityId: string,
    position: { x: number; y: number }
  ) => {
    const entity = entities.find((e) => e.id === entityId)
    if (!entity) return

    // Open the link table dialog
    setLinkTableDialogState({
      open: true,
      table,
      entityId,
      entityName: entity.display_name,
    })
  }

  const handleLinkTable = async (data: TableLinkCreate) => {
    const { entityId } = linkTableDialogState
    if (!entityId) return

    try {
      const link = await createTableLink(domainId, entityId, data)
      setTableLinks((prev) => ({
        ...prev,
        [entityId]: [...(prev[entityId] || []), link],
      }))

      // Load columns for this table
      loadTableColumns(link.table_identifier)

      setLinkTableDialogState({ open: false, table: null, entityId: "", entityName: "" })
    } catch (err) {
      throw err
    }
  }

  const handleDeleteTableLink = async (entityId: string, tableLinkId: string) => {
    if (!confirm("Are you sure you want to unlink this table?")) {
      return
    }

    try {
      await deleteTableLink(domainId, entityId, tableLinkId)
      setTableLinks((prev) => ({
        ...prev,
        [entityId]: prev[entityId].filter((l) => l.id !== tableLinkId),
      }))

      // Also remove any relationships involving this table
      setRelationships((prev) => ({
        ...prev,
        [entityId]: prev[entityId].filter(
          (r) => r.source_table_id !== tableLinkId && r.target_table_id !== tableLinkId
        ),
      }))

      if (selectedTableLinkId === tableLinkId) {
        setSelectedTableLinkId(null)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to unlink table")
    }
  }

  // Relationship operations
  const handleEditRelationship = (entityId: string, relationshipId: string) => {
    const entityRels = relationships[entityId] || []
    const relationship = entityRels.find((r) => r.id === relationshipId)
    if (relationship) {
      setRelationshipEditorState({
        open: true,
        entityId,
        relationship,
      })
    }
  }

  const handleDeleteRelationship = async (entityId: string, relationshipId: string) => {
    if (!confirm("Are you sure you want to delete this relationship?")) {
      return
    }

    try {
      await deleteRelationship(domainId, entityId, relationshipId)
      setRelationships((prev) => ({
        ...prev,
        [entityId]: prev[entityId].filter((r) => r.id !== relationshipId),
      }))
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete relationship")
    }
  }

  const handleSaveRelationship = async (
    data: RelationshipCreate | RelationshipUpdate,
    relationshipId?: string
  ) => {
    const { entityId } = relationshipEditorState
    if (!entityId) return

    try {
      if (relationshipId) {
        // Update existing relationship
        const updated = await updateRelationship(
          domainId,
          entityId,
          relationshipId,
          data as RelationshipUpdate
        )
        setRelationships((prev) => ({
          ...prev,
          [entityId]: prev[entityId].map((r) => (r.id === relationshipId ? updated : r)),
        }))
      } else {
        // Create new relationship
        const created = await createRelationship(domainId, entityId, data as RelationshipCreate)
        setRelationships((prev) => ({
          ...prev,
          [entityId]: [...(prev[entityId] || []), created],
        }))
      }
      setRelationshipEditorState({ open: false, entityId: "", relationship: null })
    } catch (err) {
      throw err
    }
  }

  const handleOpenCreateRelationship = (entityId: string) => {
    setRelationshipEditorState({
      open: true,
      entityId,
      relationship: null,
    })
  }

  // Selection handlers
  const handleSelectEntity = (entityId: string | null) => {
    setSelectedEntityId(entityId)
    setSelectedTableLinkId(null)
  }

  const handleSelectTableLink = (tableLinkId: string | null) => {
    setSelectedTableLinkId(tableLinkId)
  }

  const handleEntityUpdated = () => {
    loadDomain()
  }

  const selectedEntity = entities.find((e) => e.id === selectedEntityId)

  if (authLoading) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        <Loader2 className="h-6 w-6 animate-spin mr-2" />
        Loading...
      </div>
    )
  }

  if (!user) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        Please log in to view this domain
      </div>
    )
  }

  if (isLoading) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        <Loader2 className="h-6 w-6 animate-spin mr-2" />
        Loading domain...
      </div>
    )
  }

  if (error && !domain) {
    return (
      <div className="h-screen flex items-center justify-center p-6">
        <Alert variant="destructive" className="max-w-md">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      </div>
    )
  }

  if (!domain) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        Domain not found
      </div>
    )
  }

  const statusColors = {
    draft: "bg-yellow-500/10 text-yellow-600 border-yellow-500/20",
    published: "bg-green-500/10 text-green-600 border-green-500/20",
    archived: "bg-gray-500/10 text-gray-600 border-gray-500/20",
  }

  // Get table links for selected entity (for relationship editor)
  const selectedEntityTableLinks = selectedEntityId
    ? tableLinks[selectedEntityId] || []
    : relationshipEditorState.entityId
    ? tableLinks[relationshipEditorState.entityId] || []
    : []

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Header */}
      <header className="border-b px-4 py-3 flex-shrink-0">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Link href="/domains">
              <Button variant="ghost" size="icon" aria-label="Back to domains">
                <ArrowLeft className="h-4 w-4" />
              </Button>
            </Link>
            <div className="flex items-center gap-2">
              <Network className="h-5 w-5 text-primary" />
              <div>
                <h1 className="font-semibold">{domain.display_name}</h1>
                <p className="text-xs text-muted-foreground">
                  {domain.catalog}.{domain.namespace}
                </p>
              </div>
            </div>
            <Badge variant="outline" className={statusColors[domain.status]}>
              {domain.status}
            </Badge>
          </div>

          <div className="flex items-center gap-2">
            {selectedEntity && selectedEntityTableLinks.length >= 2 && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => handleOpenCreateRelationship(selectedEntity.id)}
              >
                <Link2 className="h-4 w-4 mr-2" />
                Add Relationship
              </Button>
            )}
            <Button variant="outline" size="sm" disabled>
              <Eye className="h-4 w-4 mr-2" />
              Preview
            </Button>
            <Button
              size="sm"
              disabled={domain.status === "archived" || entities.length === 0}
              onClick={() => setIsPublishDialogOpen(true)}
            >
              <Rocket className="h-4 w-4 mr-2" />
              Publish
            </Button>
          </div>
        </div>
      </header>

      {/* Main content area */}
      <div className="flex-1 flex overflow-hidden">
        {/* Left sidebar - Tables */}
        <TablesSidebar
          tables={availableTables}
          catalog={domain.catalog}
          onAddEntity={() => setIsCreateEntityDialogOpen(true)}
        />

        {/* Canvas */}
        <div className="flex-1 relative">
          <ReactFlowProvider>
            <DomainCanvas
              entities={entities}
              tableLinks={tableLinks}
              relationships={relationships}
              tableColumns={tableColumns}
              selectedEntityId={selectedEntityId}
              selectedTableLinkId={selectedTableLinkId}
              onSelectEntity={handleSelectEntity}
              onSelectTableLink={handleSelectTableLink}
              onUpdateEntityPosition={handleUpdateEntityPosition}
              onUpdateTableLinkPosition={handleUpdateTableLinkPosition}
              onDeleteEntity={handleDeleteEntity}
              onDeleteTableLink={handleDeleteTableLink}
              onTableDrop={handleTableDrop}
              onEditRelationship={handleEditRelationship}
              onDeleteRelationship={handleDeleteRelationship}
            />
          </ReactFlowProvider>
        </div>

        {/* Right sidebar - Entity panel */}
        {selectedEntity && (
          <EntityPanel
            domainId={domainId}
            entity={selectedEntity}
            tableLinks={tableLinks[selectedEntity.id] || []}
            relationships={relationships[selectedEntity.id] || []}
            onClose={() => setSelectedEntityId(null)}
            onUpdated={handleEntityUpdated}
            onAddRelationship={() => {
              setRelationshipEditorState({
                open: true,
                entityId: selectedEntity.id,
                relationship: null,
              })
            }}
            onEditRelationship={(relationshipId) => {
              handleEditRelationship(selectedEntity.id, relationshipId)
            }}
          />
        )}
      </div>

      {/* Error display */}
      {error && (
        <div className="absolute bottom-4 left-1/2 -translate-x-1/2">
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        </div>
      )}

      {/* Create Entity Dialog */}
      <CreateEntityDialog
        open={isCreateEntityDialogOpen}
        onOpenChange={setIsCreateEntityDialogOpen}
        onCreated={handleCreateEntity}
      />

      {/* Link Table Dialog */}
      <LinkTableDialog
        open={linkTableDialogState.open}
        onOpenChange={(open) =>
          setLinkTableDialogState((prev) => ({ ...prev, open }))
        }
        table={linkTableDialogState.table}
        entityId={linkTableDialogState.entityId}
        entityName={linkTableDialogState.entityName}
        onLink={handleLinkTable}
      />

      {/* Relationship Editor Dialog */}
      <RelationshipEditor
        open={relationshipEditorState.open}
        onOpenChange={(open) =>
          setRelationshipEditorState((prev) => ({ ...prev, open }))
        }
        tableLinks={
          relationshipEditorState.entityId
            ? tableLinks[relationshipEditorState.entityId] || []
            : []
        }
        existingRelationship={relationshipEditorState.relationship}
        tableColumns={tableColumns}
        onSave={handleSaveRelationship}
        onLoadColumns={loadTableColumns}
      />

      {/* Publish Dialog */}
      {domain && (
        <PublishDialog
          domain={domain}
          entities={entities}
          tableLinksMap={tableLinks}
          open={isPublishDialogOpen}
          onOpenChange={setIsPublishDialogOpen}
          onPublished={loadDomain}
        />
      )}
    </div>
  )
}

export default function DomainCanvasPage() {
  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      themes={["light", "dark", "tokyo-night"]}
      disableTransitionOnChange
    >
      <AuthProvider>
        <DomainCanvasPageContent />
      </AuthProvider>
    </ThemeProvider>
  )
}
