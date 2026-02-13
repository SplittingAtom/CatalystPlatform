"use client"

import { useState, useEffect } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Badge } from "@/components/ui/badge"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import {
  Loader2,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Eye,
  Code,
  Columns,
  BarChart3,
} from "lucide-react"
import type { Domain, Entity, TableLink, Field, Metric, PublishResult } from "@/types/domain-modeling"
import {
  publishDomain,
  listFields,
  listMetrics,
  previewEntitySql,
} from "@/lib/domain-modeling-api"

interface EntityPreview {
  entity: Entity
  tableLinks: TableLink[]
  fieldCount: number
  metricCount: number
  sql?: string
  isLoadingSql?: boolean
}

interface PublishDialogProps {
  domain: Domain
  entities: Entity[]
  tableLinksMap: Record<string, TableLink[]>
  open: boolean
  onOpenChange: (open: boolean) => void
  onPublished: () => void
}

export function PublishDialog({
  domain,
  entities,
  tableLinksMap,
  open,
  onOpenChange,
  onPublished,
}: PublishDialogProps) {
  const [changeReason, setChangeReason] = useState("")
  const [entityPreviews, setEntityPreviews] = useState<EntityPreview[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isPublishing, setIsPublishing] = useState(false)
  const [publishResult, setPublishResult] = useState<PublishResult | null>(null)
  const [expandedEntities, setExpandedEntities] = useState<Set<string>>(new Set())

  // Load field/metric counts for each entity
  useEffect(() => {
    if (!open) return

    setIsLoading(true)
    setPublishResult(null)
    setChangeReason("")

    Promise.all(
      entities.map(async (entity) => {
        const [fields, metrics] = await Promise.all([
          listFields(domain.id, entity.id).catch(() => []),
          listMetrics(domain.id, entity.id).catch(() => []),
        ])

        return {
          entity,
          tableLinks: tableLinksMap[entity.id] || [],
          fieldCount: fields.length,
          metricCount: metrics.length,
        }
      })
    )
      .then(setEntityPreviews)
      .finally(() => setIsLoading(false))
  }, [open, entities, domain.id, tableLinksMap])

  const toggleEntityExpanded = (entityId: string) => {
    setExpandedEntities((prev) => {
      const next = new Set(prev)
      if (next.has(entityId)) {
        next.delete(entityId)
      } else {
        next.add(entityId)
      }
      return next
    })
  }

  const loadEntitySql = async (entityId: string) => {
    setEntityPreviews((prev) =>
      prev.map((ep) =>
        ep.entity.id === entityId ? { ...ep, isLoadingSql: true } : ep
      )
    )

    try {
      const result = await previewEntitySql(domain.id, entityId)
      setEntityPreviews((prev) =>
        prev.map((ep) =>
          ep.entity.id === entityId
            ? { ...ep, sql: result.sql, isLoadingSql: false }
            : ep
        )
      )
    } catch (err) {
      console.error("Failed to load SQL:", err)
      setEntityPreviews((prev) =>
        prev.map((ep) =>
          ep.entity.id === entityId
            ? { ...ep, sql: "-- Failed to generate SQL", isLoadingSql: false }
            : ep
        )
      )
    }
  }

  const handlePublish = async () => {
    setIsPublishing(true)
    try {
      const result = await publishDomain(domain.id, changeReason ? { change_reason: changeReason } : undefined)
      setPublishResult(result)
      if (result.success) {
        onPublished()
      }
    } catch (err) {
      console.error("Failed to publish:", err)
      setPublishResult({
        success: false,
        domain_id: domain.id,
        version: domain.version,
        views_created: [],
        views_updated: [],
        errors: [err instanceof Error ? err.message : "Failed to publish domain"],
      })
    } finally {
      setIsPublishing(false)
    }
  }

  const validEntities = entityPreviews.filter(
    (ep) => ep.tableLinks.length > 0 && ep.fieldCount > 0
  )
  const invalidEntities = entityPreviews.filter(
    (ep) => ep.tableLinks.length === 0 || ep.fieldCount === 0
  )

  const canPublish = validEntities.length > 0 && !isPublishing

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[90vh]">
        <DialogHeader>
          <DialogTitle>Publish Domain</DialogTitle>
          <DialogDescription>
            Generate Iceberg Views for all entities in &ldquo;{domain.display_name}&rdquo;.
          </DialogDescription>
        </DialogHeader>

        {/* Show result if published */}
        {publishResult ? (
          <div className="py-4 space-y-4">
            {publishResult.success ? (
              <Alert className="border-green-500 bg-green-50 dark:bg-green-950">
                <CheckCircle2 className="h-4 w-4 text-green-600" />
                <AlertTitle className="text-green-600">Published Successfully</AlertTitle>
                <AlertDescription>
                  Domain published as version {publishResult.version}.
                </AlertDescription>
              </Alert>
            ) : (
              <Alert variant="destructive">
                <XCircle className="h-4 w-4" />
                <AlertTitle>Publish Failed</AlertTitle>
                <AlertDescription>
                  {publishResult.errors.join(", ")}
                </AlertDescription>
              </Alert>
            )}

            {publishResult.views_created.length > 0 && (
              <div>
                <h4 className="text-sm font-medium mb-2 flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-green-600" />
                  Views Created ({publishResult.views_created.length})
                </h4>
                <div className="space-y-1">
                  {publishResult.views_created.map((view) => (
                    <div
                      key={view}
                      className="text-sm text-muted-foreground font-mono bg-muted px-2 py-1 rounded"
                    >
                      {view}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {publishResult.views_updated.length > 0 && (
              <div>
                <h4 className="text-sm font-medium mb-2 flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-blue-600" />
                  Views Updated ({publishResult.views_updated.length})
                </h4>
                <div className="space-y-1">
                  {publishResult.views_updated.map((view) => (
                    <div
                      key={view}
                      className="text-sm text-muted-foreground font-mono bg-muted px-2 py-1 rounded"
                    >
                      {view}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <DialogFooter>
              <Button onClick={() => onOpenChange(false)}>
                Close
              </Button>
            </DialogFooter>
          </div>
        ) : (
          <>
            <div className="py-4 space-y-4">
              {isLoading ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="h-6 w-6 animate-spin" />
                </div>
              ) : (
                <>
                  {/* Target location */}
                  <div className="bg-muted rounded-lg p-3">
                    <div className="flex items-center gap-2 text-sm">
                      <Eye className="h-4 w-4 text-purple-500" />
                      <span className="text-muted-foreground">Views will be created at:</span>
                    </div>
                    <code className="text-sm font-mono mt-1 block">
                      {domain.catalog}.{domain.namespace}.*
                    </code>
                  </div>

                  {/* Warning for existing views */}
                  {domain.status === "published" && (
                    <Alert>
                      <AlertTriangle className="h-4 w-4" />
                      <AlertDescription>
                        This domain was previously published. Existing views will be updated
                        (version {domain.version} → {domain.version + 1}).
                      </AlertDescription>
                    </Alert>
                  )}

                  {/* Entity list */}
                  <div>
                    <h4 className="text-sm font-medium mb-2">
                      Entities to publish ({validEntities.length})
                    </h4>
                    <ScrollArea className="h-[200px]">
                      <div className="space-y-2">
                        {validEntities.map((ep) => (
                          <Collapsible
                            key={ep.entity.id}
                            open={expandedEntities.has(ep.entity.id)}
                            onOpenChange={() => toggleEntityExpanded(ep.entity.id)}
                          >
                            <div className="border rounded-lg">
                              <CollapsibleTrigger className="w-full p-3 flex items-center justify-between hover:bg-muted/50">
                                <div className="flex items-center gap-2">
                                  {expandedEntities.has(ep.entity.id) ? (
                                    <ChevronDown className="h-4 w-4" />
                                  ) : (
                                    <ChevronRight className="h-4 w-4" />
                                  )}
                                  <div
                                    className="w-2 h-4 rounded"
                                    style={{ backgroundColor: ep.entity.color || "#7aa2f7" }}
                                  />
                                  <span className="font-medium">{ep.entity.display_name}</span>
                                </div>
                                <div className="flex items-center gap-2">
                                  <Badge variant="outline" className="text-xs">
                                    <Columns className="h-3 w-3 mr-1" />
                                    {ep.fieldCount}
                                  </Badge>
                                  <Badge variant="outline" className="text-xs">
                                    <BarChart3 className="h-3 w-3 mr-1" />
                                    {ep.metricCount}
                                  </Badge>
                                </div>
                              </CollapsibleTrigger>
                              <CollapsibleContent>
                                <div className="px-3 pb-3 border-t">
                                  <div className="pt-2 flex items-center justify-between">
                                    <span className="text-xs text-muted-foreground font-mono">
                                      {domain.catalog}.{domain.namespace}.{ep.entity.name}
                                    </span>
                                    <Button
                                      variant="ghost"
                                      size="sm"
                                      onClick={() => loadEntitySql(ep.entity.id)}
                                      disabled={ep.isLoadingSql}
                                    >
                                      {ep.isLoadingSql ? (
                                        <Loader2 className="h-3 w-3 animate-spin" />
                                      ) : (
                                        <Code className="h-3 w-3" />
                                      )}
                                      <span className="ml-1">Preview SQL</span>
                                    </Button>
                                  </div>
                                  {ep.sql && (
                                    <pre className="mt-2 p-2 bg-muted rounded text-xs font-mono overflow-x-auto max-h-32 overflow-y-auto">
                                      {ep.sql}
                                    </pre>
                                  )}
                                </div>
                              </CollapsibleContent>
                            </div>
                          </Collapsible>
                        ))}
                      </div>
                    </ScrollArea>
                  </div>

                  {/* Invalid entities warning */}
                  {invalidEntities.length > 0 && (
                    <Alert>
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle>Incomplete Entities</AlertTitle>
                      <AlertDescription>
                        The following entities will not be published because they have no
                        linked tables or fields:
                        <ul className="mt-1 list-disc list-inside">
                          {invalidEntities.map((ep) => (
                            <li key={ep.entity.id} className="text-muted-foreground">
                              {ep.entity.display_name}
                            </li>
                          ))}
                        </ul>
                      </AlertDescription>
                    </Alert>
                  )}

                  {/* Change reason */}
                  <div className="space-y-2">
                    <Label htmlFor="change-reason">Change Reason (optional)</Label>
                    <Input
                      id="change-reason"
                      value={changeReason}
                      onChange={(e) => setChangeReason(e.target.value)}
                      placeholder="e.g., Added new metrics for Q1 reporting"
                    />
                  </div>
                </>
              )}
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handlePublish} disabled={!canPublish}>
                {isPublishing && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                Publish {validEntities.length} {validEntities.length === 1 ? "View" : "Views"}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
