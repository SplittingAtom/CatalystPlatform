"use client"

import { useState, useEffect } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import {
  X,
  ChevronDown,
  ChevronRight,
  Table2,
  Columns,
  BarChart3,
  Plus,
  Pencil,
  Save,
  Loader2,
  Code,
  Link2,
  AlertTriangle,
} from "lucide-react"
import type { Entity, TableLink, Field, Metric, Relationship } from "@/types/domain-modeling"
import {
  updateEntity,
  listFields,
  listMetrics,
  previewEntitySql,
} from "@/lib/domain-modeling-api"
import { cn } from "@/lib/utils"
import { FieldEditor } from "./field-editor"
import { BulkFieldEditor } from "./bulk-field-editor"
import { ComputedFieldEditor } from "./computed-field-editor"
import { MetricEditor } from "./metric-editor"

interface EntityPanelProps {
  domainId: string
  entity: Entity
  tableLinks: TableLink[]
  relationships: Relationship[]
  onClose: () => void
  onUpdated: () => void
  onAddRelationship: () => void
  onEditRelationship: (relationshipId: string) => void
}

export function EntityPanel({
  domainId,
  entity,
  tableLinks,
  relationships,
  onClose,
  onUpdated,
  onAddRelationship,
  onEditRelationship,
}: EntityPanelProps) {
  // General section state
  const [displayName, setDisplayName] = useState(entity.display_name)
  const [description, setDescription] = useState(entity.description || "")
  const [isEditing, setIsEditing] = useState(false)
  const [isSaving, setIsSaving] = useState(false)

  // Data state
  const [fields, setFields] = useState<Field[]>([])
  const [metrics, setMetrics] = useState<Metric[]>([])
  const [isLoadingFields, setIsLoadingFields] = useState(true)
  const [isLoadingMetrics, setIsLoadingMetrics] = useState(true)

  // Section collapse state
  const [tablesOpen, setTablesOpen] = useState(true)
  const [relationshipsOpen, setRelationshipsOpen] = useState(true)
  const [fieldsOpen, setFieldsOpen] = useState(true)
  const [metricsOpen, setMetricsOpen] = useState(true)

  // Compute which tables have no relationships (would cause CROSS JOIN)
  const tablesWithRelationships = new Set<string>()
  relationships.forEach((rel) => {
    tablesWithRelationships.add(rel.source_table_id)
    tablesWithRelationships.add(rel.target_table_id)
  })
  const orphanedTables = tableLinks.filter(
    (tl) => tableLinks.length >= 2 && !tablesWithRelationships.has(tl.id)
  )

  // Preview state
  const [previewSql, setPreviewSql] = useState<string | null>(null)
  const [isLoadingPreview, setIsLoadingPreview] = useState(false)

  // Field/Metric editor state
  const [fieldEditorOpen, setFieldEditorOpen] = useState(false)
  const [selectedField, setSelectedField] = useState<Field | undefined>(undefined)
  const [bulkFieldEditorOpen, setBulkFieldEditorOpen] = useState(false)
  const [computedFieldEditorOpen, setComputedFieldEditorOpen] = useState(false)
  const [metricEditorOpen, setMetricEditorOpen] = useState(false)
  const [selectedMetric, setSelectedMetric] = useState<Metric | undefined>(undefined)

  // Load fields and metrics
  useEffect(() => {
    setIsLoadingFields(true)
    listFields(domainId, entity.id)
      .then(setFields)
      .finally(() => setIsLoadingFields(false))

    setIsLoadingMetrics(true)
    listMetrics(domainId, entity.id)
      .then(setMetrics)
      .finally(() => setIsLoadingMetrics(false))
  }, [domainId, entity.id])

  // Reset form when entity changes
  useEffect(() => {
    setDisplayName(entity.display_name)
    setDescription(entity.description || "")
    setIsEditing(false)
  }, [entity])

  const handleSave = async () => {
    setIsSaving(true)
    try {
      await updateEntity(domainId, entity.id, {
        display_name: displayName,
        description: description || undefined,
      })
      setIsEditing(false)
      onUpdated()
    } catch (err) {
      console.error("Failed to save entity:", err)
    } finally {
      setIsSaving(false)
    }
  }

  const handlePreviewSql = async () => {
    setIsLoadingPreview(true)
    try {
      const result = await previewEntitySql(domainId, entity.id)
      setPreviewSql(result.sql)
    } catch (err) {
      console.error("Failed to generate SQL:", err)
    } finally {
      setIsLoadingPreview(false)
    }
  }

  const reloadFields = () => {
    setIsLoadingFields(true)
    listFields(domainId, entity.id)
      .then(setFields)
      .finally(() => setIsLoadingFields(false))
    onUpdated()
  }

  const reloadMetrics = () => {
    setIsLoadingMetrics(true)
    listMetrics(domainId, entity.id)
      .then(setMetrics)
      .finally(() => setIsLoadingMetrics(false))
    onUpdated()
  }

  const handleAddField = () => {
    setBulkFieldEditorOpen(true)
  }

  const handleAddComputedField = () => {
    setSelectedField(undefined)
    setComputedFieldEditorOpen(true)
  }

  const handleEditField = (field: Field) => {
    setSelectedField(field)
    // Open computed field editor for expression fields, regular editor for column fields
    if (field.expression) {
      setComputedFieldEditorOpen(true)
    } else {
      setFieldEditorOpen(true)
    }
  }

  const handleAddMetric = () => {
    setSelectedMetric(undefined)
    setMetricEditorOpen(true)
  }

  const handleEditMetric = (metric: Metric) => {
    setSelectedMetric(metric)
    setMetricEditorOpen(true)
  }

  const borderColor = entity.color || "#7aa2f7"

  return (
    <div className="w-80 border-l flex flex-col bg-background">
      {/* Header */}
      <div className="p-3 border-b flex items-center justify-between">
        <div className="flex items-center gap-2">
          <div
            className="w-1 h-6 rounded"
            style={{ backgroundColor: borderColor }}
          />
          <span className="font-medium truncate">{entity.display_name}</span>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close panel">
          <X className="h-4 w-4" />
        </Button>
      </div>

      <ScrollArea className="flex-1">
        <div className="p-3 space-y-4">
          {/* General Section */}
          <section>
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-sm font-medium">General</h3>
              {!isEditing ? (
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  onClick={() => setIsEditing(true)}
                  aria-label="Edit entity"
                >
                  <Pencil className="h-3 w-3" />
                </Button>
              ) : (
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6"
                    onClick={() => {
                      setDisplayName(entity.display_name)
                      setDescription(entity.description || "")
                      setIsEditing(false)
                    }}
                    aria-label="Cancel editing"
                  >
                    <X className="h-3 w-3" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6"
                    onClick={handleSave}
                    disabled={isSaving}
                    aria-label="Save changes"
                  >
                    {isSaving ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Save className="h-3 w-3" />
                    )}
                  </Button>
                </div>
              )}
            </div>

            <div className="space-y-3">
              <div>
                <Label className="text-xs">Name</Label>
                <p className="text-sm text-muted-foreground">{entity.name}</p>
              </div>

              <div>
                <Label className="text-xs">Display Name</Label>
                {isEditing ? (
                  <Input
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    className="h-8 text-sm"
                  />
                ) : (
                  <p className="text-sm">{entity.display_name}</p>
                )}
              </div>

              <div>
                <Label className="text-xs">Description</Label>
                {isEditing ? (
                  <Textarea
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    className="text-sm"
                    rows={2}
                  />
                ) : (
                  <p className="text-sm text-muted-foreground">
                    {entity.description || "No description"}
                  </p>
                )}
              </div>
            </div>
          </section>

          <Separator />

          {/* Linked Tables Section */}
          <Collapsible open={tablesOpen} onOpenChange={setTablesOpen}>
            <CollapsibleTrigger className="flex items-center justify-between w-full">
              <div className="flex items-center gap-2">
                {tablesOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                <Table2 className="h-4 w-4 text-muted-foreground" />
                <span className="text-sm font-medium">Linked Tables</span>
              </div>
              <Badge variant="secondary" className="text-xs">
                {tableLinks.length}
              </Badge>
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-2 overflow-hidden">
              {tableLinks.length === 0 ? (
                <p className="text-xs text-muted-foreground py-2">
                  No tables linked yet. Drag tables from the sidebar.
                </p>
              ) : (
                <div className="max-h-32 overflow-y-auto">
                  <div className="space-y-1 pr-2">
                    {tableLinks.map((link) => (
                      <div
                        key={link.id}
                        className="flex items-center justify-between p-2 rounded bg-muted/50 text-sm"
                      >
                        <div className="flex items-center gap-2">
                          <Table2 className="h-3.5 w-3.5 text-muted-foreground" />
                          <span className="truncate">{link.alias}</span>
                        </div>
                        <Badge variant="outline" className="text-xs">
                          {link.role}
                        </Badge>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="w-full mt-2"
                disabled
              >
                <Plus className="h-3 w-3 mr-2" />
                Add Table
              </Button>
            </CollapsibleContent>
          </Collapsible>

          <Separator />

          {/* Relationships Section */}
          <Collapsible open={relationshipsOpen} onOpenChange={setRelationshipsOpen}>
            <CollapsibleTrigger className="flex items-center justify-between w-full">
              <div className="flex items-center gap-2">
                {relationshipsOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                <Link2 className="h-4 w-4 text-muted-foreground" />
                <span className="text-sm font-medium">Joins</span>
                {orphanedTables.length > 0 && (
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                )}
              </div>
              <Badge variant="secondary" className="text-xs">
                {relationships.length}
              </Badge>
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-2 overflow-hidden">
              {orphanedTables.length > 0 && (
                <div className="mb-2 p-2 rounded bg-amber-500/10 border border-amber-500/20">
                  <p className="text-xs text-amber-600">
                    <AlertTriangle className="h-3 w-3 inline mr-1" />
                    {orphanedTables.length} table{orphanedTables.length > 1 ? 's have' : ' has'} no joins (will cause CROSS JOIN)
                  </p>
                </div>
              )}
              {relationships.length === 0 ? (
                <p className="text-xs text-muted-foreground py-2">
                  No joins defined. Add joins to connect tables.
                </p>
              ) : (
                <div className="max-h-32 overflow-y-auto">
                  <div className="space-y-1 pr-2">
                    {relationships.map((rel) => {
                      const sourceTable = tableLinks.find((t) => t.id === rel.source_table_id)
                      const targetTable = tableLinks.find((t) => t.id === rel.target_table_id)
                      return (
                        <div
                          key={rel.id}
                          className="flex items-center justify-between p-2 rounded bg-muted/50 text-sm cursor-pointer hover:bg-muted transition-colors"
                          onClick={() => onEditRelationship(rel.id)}
                        >
                          <div className="flex items-center gap-2">
                            <span className="truncate">
                              {sourceTable?.alias} → {targetTable?.alias}
                            </span>
                          </div>
                          <Badge variant="outline" className="text-xs uppercase">
                            {rel.join_type}
                          </Badge>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="w-full mt-2"
                onClick={onAddRelationship}
                disabled={tableLinks.length < 2}
              >
                <Plus className="h-3 w-3 mr-2" />
                Add Join
              </Button>
            </CollapsibleContent>
          </Collapsible>

          <Separator />

          {/* Fields Section */}
          <Collapsible open={fieldsOpen} onOpenChange={setFieldsOpen}>
            <CollapsibleTrigger className="flex items-center justify-between w-full">
              <div className="flex items-center gap-2">
                {fieldsOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                <Columns className="h-4 w-4 text-muted-foreground" />
                <span className="text-sm font-medium">Fields</span>
              </div>
              <Badge variant="secondary" className="text-xs">
                {isLoadingFields ? "..." : fields.length}
              </Badge>
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-2 overflow-hidden">
              {isLoadingFields ? (
                <div className="flex items-center justify-center py-4">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              ) : fields.length === 0 ? (
                <p className="text-xs text-muted-foreground py-2">
                  No fields defined. Link tables to import fields.
                </p>
              ) : (
                <div className="max-h-48 overflow-y-auto">
                  <div className="space-y-1 pr-2">
                    {fields.map((field) => (
                      <div
                        key={field.id}
                        className="flex items-center justify-between p-2 rounded bg-muted/50 text-sm cursor-pointer hover:bg-muted transition-colors"
                        onClick={() => handleEditField(field)}
                      >
                        <div className="flex items-center gap-2">
                          <span className={cn(!field.is_visible && "opacity-50")}>
                            {field.display_name}
                          </span>
                          {field.expression && (
                            <Badge variant="secondary" className="text-xs">
                              fx
                            </Badge>
                          )}
                          {field.is_dimension && (
                            <Badge variant="outline" className="text-xs">
                              dim
                            </Badge>
                          )}
                        </div>
                        <span className="text-xs text-muted-foreground">
                          {field.data_type}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <div className="flex gap-2 mt-2">
                <Button
                  variant="ghost"
                  size="sm"
                  className="flex-1"
                  onClick={handleAddField}
                  disabled={tableLinks.length === 0}
                >
                  <Plus className="h-3 w-3 mr-2" />
                  Add Fields
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="flex-1"
                  onClick={handleAddComputedField}
                  disabled={tableLinks.length === 0}
                >
                  <Plus className="h-3 w-3 mr-2" />
                  Computed
                </Button>
              </div>
            </CollapsibleContent>
          </Collapsible>

          <Separator />

          {/* Metrics Section */}
          <Collapsible open={metricsOpen} onOpenChange={setMetricsOpen}>
            <CollapsibleTrigger className="flex items-center justify-between w-full">
              <div className="flex items-center gap-2">
                {metricsOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                <BarChart3 className="h-4 w-4 text-muted-foreground" />
                <span className="text-sm font-medium">Metrics</span>
              </div>
              <Badge variant="secondary" className="text-xs">
                {isLoadingMetrics ? "..." : metrics.length}
              </Badge>
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-2 overflow-hidden">
              {isLoadingMetrics ? (
                <div className="flex items-center justify-center py-4">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              ) : metrics.length === 0 ? (
                <p className="text-xs text-muted-foreground py-2">
                  No metrics defined yet.
                </p>
              ) : (
                <div className="max-h-48 overflow-y-auto">
                  <div className="space-y-1 pr-2">
                    {metrics.map((metric) => (
                      <div
                        key={metric.id}
                        className="p-2 rounded bg-muted/50 text-sm cursor-pointer hover:bg-muted transition-colors"
                        onClick={() => handleEditMetric(metric)}
                      >
                        <div className="flex items-center justify-between">
                          <span>{metric.display_name}</span>
                          <Badge variant="outline" className="text-xs">
                            {metric.format || metric.aggregation}
                          </Badge>
                        </div>
                        <p className="text-xs text-muted-foreground mt-1 truncate">
                          {metric.expression}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="w-full mt-2"
                onClick={handleAddMetric}
                disabled={tableLinks.length === 0}
              >
                <Plus className="h-3 w-3 mr-2" />
                Add Metric
              </Button>
            </CollapsibleContent>
          </Collapsible>
        </div>
      </ScrollArea>

      {/* Footer - Preview SQL */}
      <div className="p-3 border-t">
        <Button
          variant="outline"
          size="sm"
          className="w-full"
          onClick={handlePreviewSql}
          disabled={isLoadingPreview || tableLinks.length === 0}
        >
          {isLoadingPreview ? (
            <Loader2 className="h-4 w-4 mr-2 animate-spin" />
          ) : (
            <Code className="h-4 w-4 mr-2" />
          )}
          View Generated SQL
        </Button>

        {previewSql && (
          <div className="mt-2 p-2 rounded bg-muted text-xs font-mono overflow-x-auto max-h-32 overflow-y-auto">
            <pre>{previewSql}</pre>
          </div>
        )}
      </div>

      {/* Field Editor Dialog (for editing existing fields) */}
      <FieldEditor
        domainId={domainId}
        entityId={entity.id}
        tableLinks={tableLinks}
        field={selectedField}
        open={fieldEditorOpen}
        onOpenChange={setFieldEditorOpen}
        onSaved={reloadFields}
      />

      {/* Bulk Field Editor Dialog (for adding new fields) */}
      <BulkFieldEditor
        domainId={domainId}
        entityId={entity.id}
        tableLinks={tableLinks}
        open={bulkFieldEditorOpen}
        onOpenChange={setBulkFieldEditorOpen}
        onSaved={reloadFields}
      />

      {/* Computed Field Editor Dialog */}
      <ComputedFieldEditor
        domainId={domainId}
        entityId={entity.id}
        tableLinks={tableLinks}
        field={selectedField}
        open={computedFieldEditorOpen}
        onOpenChange={setComputedFieldEditorOpen}
        onSaved={reloadFields}
      />

      {/* Metric Editor Dialog */}
      <MetricEditor
        domainId={domainId}
        entityId={entity.id}
        tableLinks={tableLinks}
        metric={selectedMetric}
        open={metricEditorOpen}
        onOpenChange={setMetricEditorOpen}
        onSaved={reloadMetrics}
      />
    </div>
  )
}
