"use client"

import { useState, useEffect, useCallback } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Switch } from "@/components/ui/switch"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Loader2,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Info,
} from "lucide-react"
import type {
  Metric,
  MetricCreate,
  MetricUpdate,
  MetricAggregation,
  MetricValidationResult,
  TableLink,
  Field,
} from "@/types/domain-modeling"
import {
  createMetric,
  updateMetric,
  deleteMetric,
  validateMetricExpression,
  listFields,
  listMetrics,
} from "@/lib/domain-modeling-api"

interface MetricEditorProps {
  domainId: string
  entityId: string
  tableLinks: TableLink[]
  metric?: Metric // If provided, we're editing; otherwise creating
  open: boolean
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}

const AGGREGATION_OPTIONS: { value: MetricAggregation; label: string; description: string }[] = [
  { value: "sum", label: "SUM", description: "Sum of values" },
  { value: "avg", label: "AVG", description: "Average of values" },
  { value: "count", label: "COUNT", description: "Count of rows" },
  { value: "min", label: "MIN", description: "Minimum value" },
  { value: "max", label: "MAX", description: "Maximum value" },
  { value: "none", label: "None", description: "No aggregation (calculated)" },
]

const FORMAT_OPTIONS = [
  { value: "none", label: "None" },
  { value: "currency", label: "Currency ($1,234.56)" },
  { value: "percentage", label: "Percentage (12.3%)" },
  { value: "number", label: "Number (1,234)" },
  { value: "decimal", label: "Decimal (1,234.56)" },
]

export function MetricEditor({
  domainId,
  entityId,
  tableLinks,
  metric,
  open,
  onOpenChange,
  onSaved,
}: MetricEditorProps) {
  const isEditing = !!metric

  // Form state
  const [name, setName] = useState(metric?.name || "")
  const [displayName, setDisplayName] = useState(metric?.display_name || "")
  const [description, setDescription] = useState(metric?.description || "")
  const [expression, setExpression] = useState(metric?.expression || "")
  const [dataType, setDataType] = useState(metric?.data_type || "double")
  const [format, setFormat] = useState(metric?.format || "none")
  const [aggregation, setAggregation] = useState<MetricAggregation>(metric?.aggregation || "sum")
  const [isAdditive, setIsAdditive] = useState(metric?.is_additive ?? true)

  // Validation state
  const [validation, setValidation] = useState<MetricValidationResult | null>(null)
  const [isValidating, setIsValidating] = useState(false)

  // Reference data for expression help
  const [fields, setFields] = useState<Field[]>([])
  const [otherMetrics, setOtherMetrics] = useState<Metric[]>([])
  const [isLoadingRefs, setIsLoadingRefs] = useState(true)

  // Save/delete state
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [isDeleting, setIsDeleting] = useState(false)

  // Load fields and other metrics for expression help
  useEffect(() => {
    if (open) {
      setIsLoadingRefs(true)
      Promise.all([
        listFields(domainId, entityId),
        listMetrics(domainId, entityId),
      ])
        .then(([fieldsData, metricsData]) => {
          setFields(fieldsData)
          // Filter out current metric if editing
          setOtherMetrics(
            metric ? metricsData.filter(m => m.id !== metric.id) : metricsData
          )
        })
        .catch(console.error)
        .finally(() => setIsLoadingRefs(false))
    }
  }, [open, domainId, entityId, metric])

  // Reset form when dialog opens/closes or metric changes
  useEffect(() => {
    if (open) {
      if (metric) {
        setName(metric.name)
        setDisplayName(metric.display_name)
        setDescription(metric.description || "")
        setExpression(metric.expression)
        setDataType(metric.data_type)
        setFormat(metric.format || "none")
        setAggregation(metric.aggregation)
        setIsAdditive(metric.is_additive)
      } else {
        setName("")
        setDisplayName("")
        setDescription("")
        setExpression("")
        setDataType("double")
        setFormat("none")
        setAggregation("sum")
        setIsAdditive(true)
      }
      setValidation(null)
      setError(null)
    }
  }, [open, metric])

  // Debounced validation
  const validateExpression = useCallback(async () => {
    if (!expression.trim()) {
      setValidation(null)
      return
    }

    setIsValidating(true)
    try {
      const result = await validateMetricExpression(domainId, entityId, expression)
      setValidation(result)
    } catch (err) {
      console.error("Validation failed:", err)
      setValidation({
        valid: false,
        sql: null,
        errors: [err instanceof Error ? err.message : "Validation failed"],
        warnings: [],
        referenced_columns: [],
        referenced_metrics: [],
      })
    } finally {
      setIsValidating(false)
    }
  }, [domainId, entityId, expression])

  // Validate on expression change (debounced)
  useEffect(() => {
    if (!open) return

    const timer = setTimeout(() => {
      validateExpression()
    }, 500)

    return () => clearTimeout(timer)
  }, [expression, open, validateExpression])

  // Auto-generate name from display name
  const handleDisplayNameChange = (value: string) => {
    setDisplayName(value)
    if (!isEditing) {
      setName(value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""))
    }
  }

  // Insert reference into expression
  const insertFieldRef = (fieldName: string, tableAlias: string) => {
    const ref = `${tableAlias}.${fieldName}`
    setExpression(prev => prev + ref)
  }

  const insertMetricRef = (metricName: string) => {
    const ref = `\${${metricName}}`
    setExpression(prev => prev + ref)
  }

  const handleSave = async () => {
    setError(null)
    setIsSaving(true)

    try {
      if (isEditing && metric) {
        const update: MetricUpdate = {
          display_name: displayName,
          description: description || undefined,
          expression,
          data_type: dataType,
          format: format === "none" ? undefined : format,
          aggregation,
          is_additive: isAdditive,
        }
        await updateMetric(domainId, entityId, metric.id, update)
      } else {
        const create: MetricCreate = {
          name,
          display_name: displayName,
          description: description || undefined,
          expression,
          data_type: dataType,
          format: format === "none" ? undefined : format,
          aggregation,
          is_additive: isAdditive,
        }
        await createMetric(domainId, entityId, create)
      }

      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to save metric:", err)
      setError(err instanceof Error ? err.message : "Failed to save metric")
    } finally {
      setIsSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!metric) return

    setIsDeleting(true)
    try {
      await deleteMetric(domainId, entityId, metric.id)
      onSaved()
      onOpenChange(false)
    } catch (err) {
      console.error("Failed to delete metric:", err)
      setError(err instanceof Error ? err.message : "Failed to delete metric")
    } finally {
      setIsDeleting(false)
      setShowDeleteConfirm(false)
    }
  }

  const isValid =
    name.trim().length > 0 &&
    displayName.trim().length > 0 &&
    expression.trim().length > 0 &&
    (validation?.valid ?? false)

  // Group fields by table link
  const fieldsByTable = tableLinks.map(link => ({
    link,
    fields: fields.filter(f => f.source_table_id === link.id),
  })).filter(g => g.fields.length > 0)

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-[700px] max-h-[90vh]">
          <DialogHeader>
            <DialogTitle>{isEditing ? "Edit Metric" : "Create Metric"}</DialogTitle>
            <DialogDescription>
              Define a calculated measure using aggregation expressions.
            </DialogDescription>
          </DialogHeader>

          <div className="grid grid-cols-2 gap-4 py-4">
            {/* Left column - Form */}
            <div className="space-y-4">
              {/* Display Name */}
              <div className="space-y-2">
                <Label>Display Name</Label>
                <Input
                  value={displayName}
                  onChange={(e) => handleDisplayNameChange(e.target.value)}
                  placeholder="Revenue"
                />
              </div>

              {/* Name */}
              <div className="space-y-2">
                <Label>Internal Name</Label>
                {isEditing ? (
                  <p className="text-sm text-muted-foreground">{metric?.name}</p>
                ) : (
                  <Input
                    value={name}
                    onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
                    placeholder="revenue"
                  />
                )}
              </div>

              {/* Expression */}
              <div className="space-y-2">
                <Label>Expression</Label>
                <Textarea
                  value={expression}
                  onChange={(e) => setExpression(e.target.value)}
                  placeholder="SUM(orders.amount)"
                  className="font-mono text-sm"
                  rows={3}
                />
                <p className="text-xs text-muted-foreground">
                  Use <code className="bg-muted px-1 rounded">alias.column</code> for columns,{" "}
                  <code className="bg-muted px-1 rounded">${"{metric}"}</code> for other metrics
                </p>
              </div>

              {/* Validation Status */}
              {expression && (
                <div className="space-y-2">
                  {isValidating ? (
                    <div className="flex items-center gap-2 text-sm text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Validating...
                    </div>
                  ) : validation ? (
                    <div className="space-y-2">
                      {validation.valid ? (
                        <div className="flex items-center gap-2 text-sm text-green-600">
                          <CheckCircle2 className="h-4 w-4" />
                          Expression is valid
                        </div>
                      ) : (
                        <div className="flex items-center gap-2 text-sm text-destructive">
                          <XCircle className="h-4 w-4" />
                          Expression has errors
                        </div>
                      )}

                      {validation.errors.length > 0 && (
                        <Alert variant="destructive">
                          <AlertDescription>
                            {validation.errors.map((err, i) => (
                              <div key={i}>{err}</div>
                            ))}
                          </AlertDescription>
                        </Alert>
                      )}

                      {validation.warnings.length > 0 && (
                        <Alert>
                          <AlertTriangle className="h-4 w-4" />
                          <AlertDescription>
                            {validation.warnings.map((warn, i) => (
                              <div key={i}>{warn}</div>
                            ))}
                          </AlertDescription>
                        </Alert>
                      )}

                      {validation.sql && (
                        <div className="text-xs">
                          <Label className="text-xs">Generated SQL</Label>
                          <pre className="bg-muted p-2 rounded text-xs font-mono overflow-x-auto">
                            {validation.sql}
                          </pre>
                        </div>
                      )}
                    </div>
                  ) : null}
                </div>
              )}

              {/* Aggregation */}
              <div className="space-y-2">
                <Label>Default Aggregation</Label>
                <Select value={aggregation} onValueChange={(v) => setAggregation(v as MetricAggregation)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {AGGREGATION_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        <span className="font-medium">{opt.label}</span>
                        <span className="text-muted-foreground ml-2 text-xs">
                          {opt.description}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {/* Format */}
              <div className="space-y-2">
                <Label>Format</Label>
                <Select value={format} onValueChange={setFormat}>
                  <SelectTrigger>
                    <SelectValue placeholder="None" />
                  </SelectTrigger>
                  <SelectContent>
                    {FORMAT_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {/* Is Additive */}
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <Label>Additive</Label>
                  <p className="text-xs text-muted-foreground">
                    Can be summed across dimensions
                  </p>
                </div>
                <Switch
                  checked={isAdditive}
                  onCheckedChange={setIsAdditive}
                />
              </div>

              {/* Description */}
              <div className="space-y-2">
                <Label>Description</Label>
                <Textarea
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Business definition and calculation explanation"
                  rows={2}
                />
              </div>

              {error && (
                <Alert variant="destructive">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
            </div>

            {/* Right column - Reference panel */}
            <div className="border-l pl-4">
              <div className="space-y-4">
                <div>
                  <Label className="text-sm font-medium flex items-center gap-2">
                    <Info className="h-4 w-4" />
                    Available References
                  </Label>
                  <p className="text-xs text-muted-foreground mt-1">
                    Click to insert into expression
                  </p>
                </div>

                {isLoadingRefs ? (
                  <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Loading...
                  </div>
                ) : (
                  <ScrollArea className="h-[400px]">
                    {/* Fields by table */}
                    <div className="space-y-3">
                      <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        Fields
                      </h4>
                      {fieldsByTable.length === 0 ? (
                        <p className="text-xs text-muted-foreground">
                          No fields available
                        </p>
                      ) : (
                        fieldsByTable.map(({ link, fields: tableFields }) => (
                          <div key={link.id} className="space-y-1">
                            <p className="text-xs font-medium">{link.alias}</p>
                            <div className="flex flex-wrap gap-1">
                              {tableFields.filter((f) => f.source_column).map((field) => (
                                <Badge
                                  key={field.id}
                                  variant="outline"
                                  className="cursor-pointer hover:bg-accent text-xs"
                                  onClick={() => insertFieldRef(field.source_column!, link.alias)}
                                >
                                  {field.name}
                                </Badge>
                              ))}
                            </div>
                          </div>
                        ))
                      )}
                    </div>

                    {/* Other metrics */}
                    {otherMetrics.length > 0 && (
                      <div className="space-y-2 mt-4">
                        <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">
                          Metrics
                        </h4>
                        <div className="flex flex-wrap gap-1">
                          {otherMetrics.map((m) => (
                            <Badge
                              key={m.id}
                              variant="secondary"
                              className="cursor-pointer hover:bg-accent text-xs"
                              onClick={() => insertMetricRef(m.name)}
                            >
                              ${"{" + m.name + "}"}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Expression examples */}
                    <div className="space-y-2 mt-4">
                      <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        Examples
                      </h4>
                      <div className="space-y-1 text-xs font-mono">
                        <p className="text-muted-foreground">SUM(orders.amount)</p>
                        <p className="text-muted-foreground">COUNT(orders.id)</p>
                        <p className="text-muted-foreground">AVG(orders.total)</p>
                        <p className="text-muted-foreground">${"{revenue}"} / ${"{orders_count}"}</p>
                        <p className="text-muted-foreground">SUM(x) WHERE status = &apos;active&apos;</p>
                      </div>
                    </div>
                  </ScrollArea>
                )}
              </div>
            </div>
          </div>

          <DialogFooter className="flex justify-between">
            {isEditing && (
              <Button
                variant="destructive"
                onClick={() => setShowDeleteConfirm(true)}
                disabled={isSaving || isDeleting}
              >
                Delete
              </Button>
            )}
            <div className="flex gap-2 ml-auto">
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={handleSave} disabled={!isValid || isSaving}>
                {isSaving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                {isEditing ? "Save Changes" : "Create Metric"}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation */}
      <AlertDialog open={showDeleteConfirm} onOpenChange={setShowDeleteConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Metric</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete &ldquo;{metric?.display_name}&rdquo;? This action cannot be undone.
              {metric?.depends_on && metric.depends_on.length > 0 && (
                <span className="block mt-2 text-amber-600">
                  Warning: Other metrics may depend on this metric.
                </span>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {isDeleting && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
