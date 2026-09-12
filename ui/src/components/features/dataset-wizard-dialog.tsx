"use client";

/**
 * Training Dataset wizard (CAT-142, spec user story 2).
 *
 * Steps: spine (table or SQL) → feature views + column subsets →
 * leakage-safe preview (same generated SQL, hard cap) → output table →
 * build. Validation warnings (future spine rows, static dims, name
 * collisions) are rendered loudly at the preview step (D2/D3).
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, AlertTriangle, ChevronLeft, ChevronRight, Database, Loader2, Rocket } from "lucide-react";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Checkbox } from "@/components/ui/checkbox";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ScrollArea } from "@/components/ui/scroll-area";
import { toast } from "sonner";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";
import { executeSqlPaginated, getFullTableInfo } from "@/lib/api";
import {
  createTrainingDataset,
  listFeatureViews,
  parseFeatureApiError,
  previewTrainingDataset,
} from "@/lib/api/features";
import { RegisterFeatureViewDialog } from "./register-feature-view-dialog";
import type {
  DatasetViewRef,
  FeatureViewSummary,
  Spine,
  SpineType,
  TrainingDatasetPreviewResponse,
  ValidationWarning,
} from "@/types/features";
import { FEATURE_NAME_PATTERN } from "@/types/features";

const STEPS = ["Spine", "Feature Views", "Preview", "Output"] as const;

interface DatasetWizardDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSuccess: () => void;
  /** View names preselected on open (e.g. an entity's views from its detail
   * panel). Pass a stable reference — a new array identity refetches. */
  initialViews?: string[];
  /** Prefill the spine as a SQL spine (e.g. "use this query as the spine"
   * from the Query tool). When set, the wizard opens on a SQL spine. */
  initialSpineSql?: string;
  /** Prefill the spine timestamp column (e.g. guessed from the query's
   * result schema). */
  initialTimestampColumn?: string;
  /** Known spine columns (the Query tool passes its result schema) — saves
   * re-running the query to populate the timestamp dropdown. */
  initialSpineColumns?: SchemaColumn[];
}

interface SchemaColumn {
  name: string;
  type: string;
}

const isTemporal = (type: string) => /timestamp|date/i.test(type);

/** Best-guess timestamp column: conventional names first, then the first
 * timestamp/date-typed column. */
function guessTimestamp(columns: SchemaColumn[]): string | undefined {
  const hints = ["as_of", "event_time", "event_ts", "ts", "timestamp", "date"];
  const byName = columns.find((c) => hints.includes(c.name.toLowerCase()));
  const byType = columns.find((c) => isTemporal(c.type));
  return (byName ?? byType)?.name;
}

interface ViewSelection {
  selected: boolean;
  /** Column subset; empty set means "all columns". */
  columns: Set<string>;
}

export function DatasetWizardDialog({
  open,
  onOpenChange,
  onSuccess,
  initialViews,
  initialSpineSql,
  initialTimestampColumn,
  initialSpineColumns,
}: DatasetWizardDialogProps) {
  const [step, setStep] = useState(0);

  // Step 1 — spine
  const [spineType, setSpineType] = useState<SpineType>("table");
  const [spineTable, setSpineTable] = useState("");
  const [spineSql, setSpineSql] = useState("");
  const [timestampColumn, setTimestampColumn] = useState("");
  // Resolved spine columns (drive the timestamp dropdown); null = unknown,
  // which falls back to a free-text input.
  const [spineColumns, setSpineColumns] = useState<SchemaColumn[] | null>(null);
  const [spineColumnsLoading, setSpineColumnsLoading] = useState(false);
  // "New feature view" hand-off (Views step)
  const [nfvTablePath, setNfvTablePath] = useState("");
  const [nfvColumns, setNfvColumns] = useState<SchemaColumn[]>([]);
  const [nfvOpen, setNfvOpen] = useState(false);

  // Step 2 — views
  const [views, setViews] = useState<FeatureViewSummary[]>([]);
  const [viewsLoading, setViewsLoading] = useState(false);
  const [selections, setSelections] = useState<Record<string, ViewSelection>>({});

  // Step 3 — preview
  const [preview, setPreview] = useState<TrainingDatasetPreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewErrors, setPreviewErrors] = useState<string[]>([]);

  // Step 4 — output + build
  const [name, setName] = useState("");
  const [outputNamespace, setOutputNamespace] = useState("");
  const [outputTable, setOutputTable] = useState("");
  const [building, setBuilding] = useState(false);
  const [buildErrors, setBuildErrors] = useState<string[]>([]);

  useEffect(() => {
    if (open) {
      // Prefill (Query tool hand-off) — applied on every open so a changed
      // query re-seeds the spine.
      if (initialSpineSql) {
        setSpineType("sql");
        setSpineSql(initialSpineSql);
      }
      if (initialTimestampColumn) setTimestampColumn(initialTimestampColumn);
      if (initialSpineColumns?.length) setSpineColumns(initialSpineColumns);
    } else {
      setStep(0);
      setSpineType("table");
      setSpineTable("");
      setSpineSql("");
      setTimestampColumn("");
      setSpineColumns(null);
      setNfvOpen(false);
      setNfvTablePath("");
      setNfvColumns([]);
      setSelections({});
      setPreview(null);
      setPreviewErrors([]);
      setName("");
      setOutputNamespace("");
      setOutputTable("");
      setBuildErrors([]);
    }
  }, [open, initialSpineSql, initialTimestampColumn, initialSpineColumns]);

  // ── Spine column resolution (feeds the timestamp dropdown) ──────────────

  // Table spine: read the table's schema once a full identifier is set.
  useEffect(() => {
    if (!open || spineType !== "table") return;
    const parts = spineTable.split(".");
    if (parts.length < 3 || parts.some((p) => !p.trim())) {
      setSpineColumns(null);
      return;
    }
    let stale = false;
    setSpineColumnsLoading(true);
    getFullTableInfo(parts[0], parts.slice(1, -1).join("."), parts[parts.length - 1])
      .then((result) => {
        if (stale) return;
        setSpineColumns(
          result.data
            ? result.data.schema.map(({ name, type }) => ({ name, type }))
            : null
        );
      })
      .finally(() => {
        if (!stale) setSpineColumnsLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [open, spineType, spineTable]);

  // SQL spine: detect the result columns by running the query for one row
  // (debounced). Skipped when the Query tool already handed us the schema.
  useEffect(() => {
    if (!open || spineType !== "sql") return;
    const sql = spineSql.trim();
    if (!sql) {
      setSpineColumns(null);
      return;
    }
    if (sql === initialSpineSql?.trim() && initialSpineColumns?.length) {
      setSpineColumns(initialSpineColumns);
      return;
    }
    let stale = false;
    const handle = setTimeout(() => {
      setSpineColumnsLoading(true);
      executeSqlPaginated(sql, 1, 0)
        .then((result) => {
          if (!stale) setSpineColumns(result.data?.schema ?? null);
        })
        .finally(() => {
          if (!stale) setSpineColumnsLoading(false);
        });
    }, 900);
    return () => {
      stale = true;
      clearTimeout(handle);
    };
  }, [open, spineType, spineSql, initialSpineSql, initialSpineColumns]);

  // Preselect a timestamp-typed column whenever the resolved columns no
  // longer contain the current choice (or none is chosen yet).
  useEffect(() => {
    if (!spineColumns?.length) return;
    if (timestampColumn && spineColumns.some((c) => c.name === timestampColumn)) {
      return;
    }
    const guess = guessTimestamp(spineColumns);
    if (guess) setTimestampColumn(guess);
  }, [spineColumns, timestampColumn]);

  useEffect(() => {
    if (!open) return;
    setViewsLoading(true);
    listFeatureViews().then((result) => {
      if (result.data) {
        setViews(result.data.views);
        if (initialViews && initialViews.length > 0) {
          const known = new Set(result.data.views.map((view) => view.name));
          setSelections(
            Object.fromEntries(
              initialViews
                .filter((viewName) => known.has(viewName))
                .map((viewName) => [
                  viewName,
                  { selected: true, columns: new Set<string>() },
                ])
            )
          );
        }
      }
      setViewsLoading(false);
    });
  }, [open, initialViews]);

  const spine: Spine = useMemo(
    () =>
      spineType === "table"
        ? { type: "table", identifier: spineTable, timestamp_column: timestampColumn }
        : { type: "sql", sql: spineSql, timestamp_column: timestampColumn },
    [spineType, spineTable, spineSql, timestampColumn]
  );

  const featureViewRefs: DatasetViewRef[] = useMemo(
    () =>
      views
        .filter((view) => selections[view.name]?.selected)
        .map((view) => {
          const columns = selections[view.name]?.columns;
          return columns && columns.size > 0
            ? { view: view.name, columns: [...columns] }
            : { view: view.name };
        }),
    [views, selections]
  );

  const spineValid =
    timestampColumn.trim().length > 0 &&
    (spineType === "table" ? spineTable.includes(".") : spineSql.trim().length > 0);
  const viewsValid = featureViewRefs.length > 0;
  const outputValid =
    FEATURE_NAME_PATTERN.test(name) &&
    outputNamespace.includes(".") &&
    outputTable.trim().length > 0;

  const runPreview = useCallback(async () => {
    setPreviewLoading(true);
    setPreview(null);
    setPreviewErrors([]);
    const result = await previewTrainingDataset({
      spine,
      feature_views: featureViewRefs,
      limit: 100,
    });
    setPreviewLoading(false);
    if (result.error) {
      setPreviewErrors(parseFeatureApiError(result.error));
    } else if (result.data) {
      setPreview(result.data);
    }
  }, [spine, featureViewRefs]);

  useEffect(() => {
    if (step === 2 && !preview && !previewLoading) {
      runPreview();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  function toggleView(view: FeatureViewSummary, selected: boolean) {
    setSelections((previous) => ({
      ...previous,
      [view.name]: { selected, columns: previous[view.name]?.columns ?? new Set() },
    }));
    setPreview(null);
  }

  function toggleColumn(viewName: string, column: string, checked: boolean) {
    setSelections((previous) => {
      const current = previous[viewName] ?? { selected: true, columns: new Set<string>() };
      const columns = new Set(current.columns);
      if (checked) {
        columns.add(column);
      } else {
        columns.delete(column);
      }
      return { ...previous, [viewName]: { ...current, columns } };
    });
    setPreview(null);
  }

  /** Views step "New feature view": pick a source table, read its schema,
   * then open the register dialog (which can also create a new entity). */
  async function handleNewViewFromTable(tablePath: string) {
    const result = await getFullTableInfo(
      tablePath.split(".")[0],
      tablePath.split(".").slice(1, -1).join("."),
      tablePath.split(".").pop() ?? ""
    );
    if (result.error || !result.data) {
      toast.error(`Couldn't read the schema of ${tablePath}`);
      return;
    }
    setNfvTablePath(tablePath);
    setNfvColumns(result.data.schema.map(({ name, type }) => ({ name, type })));
    setNfvOpen(true);
  }

  /** After an inline registration: refresh the list and select the view. */
  function handleViewRegistered(viewName: string) {
    listFeatureViews().then((result) => {
      if (result.data) setViews(result.data.views);
      setSelections((previous) => ({
        ...previous,
        [viewName]: { selected: true, columns: new Set<string>() },
      }));
      setPreview(null);
    });
  }

  async function handleBuild() {
    setBuilding(true);
    setBuildErrors([]);
    const result = await createTrainingDataset({
      name,
      spine,
      feature_views: featureViewRefs,
      output: { type: "iceberg", namespace: outputNamespace, table: outputTable },
    });
    setBuilding(false);
    if (result.error) {
      setBuildErrors(parseFeatureApiError(result.error));
      return;
    }
    toast.success(`Build started for "${name}"`);
    onOpenChange(false);
    onSuccess();
  }

  const canNext =
    (step === 0 && spineValid) ||
    (step === 1 && viewsValid) ||
    (step === 2 && preview !== null && previewErrors.length === 0);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>New Training Dataset</DialogTitle>
          <DialogDescription>
            Point-in-time-correct join, generated and snapshot-pinned — never
            hand-written.
          </DialogDescription>
        </DialogHeader>

        <StepIndicator step={step} />

        <div className="flex-1 overflow-y-auto pr-1 min-h-[280px]">
          {step === 0 && (
            <SpineStep
              spineType={spineType}
              onSpineTypeChange={(value) => {
                setSpineType(value);
                setPreview(null);
              }}
              spineTable={spineTable}
              onSpineTableChange={(value) => {
                setSpineTable(value);
                setPreview(null);
              }}
              spineSql={spineSql}
              onSpineSqlChange={(value) => {
                setSpineSql(value);
                setPreview(null);
              }}
              timestampColumn={timestampColumn}
              onTimestampColumnChange={(value) => {
                setTimestampColumn(value);
                setPreview(null);
              }}
              columns={spineColumns}
              columnsLoading={spineColumnsLoading}
            />
          )}

          {step === 1 && (
            <ViewsStep
              views={views}
              loading={viewsLoading}
              selections={selections}
              onToggleView={toggleView}
              onToggleColumn={toggleColumn}
              onNewViewFromTable={handleNewViewFromTable}
            />
          )}

          {step === 2 && (
            <PreviewStep
              preview={preview}
              loading={previewLoading}
              errors={previewErrors}
              onRetry={runPreview}
            />
          )}

          {step === 3 && (
            <OutputStep
              name={name}
              onNameChange={setName}
              namespace={outputNamespace}
              onNamespaceChange={setOutputNamespace}
              table={outputTable}
              onTableChange={setOutputTable}
              errors={buildErrors}
            />
          )}
        </div>

        <DialogFooter className="flex-shrink-0 gap-2">
          {step > 0 && (
            <Button variant="outline" onClick={() => setStep(step - 1)} disabled={building}>
              <ChevronLeft className="h-4 w-4 mr-1" />
              Back
            </Button>
          )}
          {step < STEPS.length - 1 ? (
            <Button onClick={() => setStep(step + 1)} disabled={!canNext}>
              Next
              <ChevronRight className="h-4 w-4 ml-1" />
            </Button>
          ) : (
            <Button onClick={handleBuild} disabled={!outputValid || building}>
              {building ? (
                <Loader2 className="h-4 w-4 mr-1 animate-spin" />
              ) : (
                <Rocket className="h-4 w-4 mr-1" />
              )}
              {building ? "Starting..." : "Build Dataset"}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>

      {/* Inline feature-view registration (Views step). The register dialog
          itself supports creating a new entity inline. */}
      {nfvTablePath && (
        <RegisterFeatureViewDialog
          open={nfvOpen}
          onOpenChange={setNfvOpen}
          tablePath={nfvTablePath}
          columns={nfvColumns}
          onSuccess={handleViewRegistered}
        />
      )}
    </Dialog>
  );
}

function StepIndicator({ step }: { step: number }) {
  return (
    <div className="flex items-center gap-2 flex-shrink-0">
      {STEPS.map((label, index) => (
        <div key={label} className="flex items-center gap-2">
          <div
            className={`flex items-center gap-1.5 text-xs font-medium ${
              index === step
                ? "text-primary"
                : index < step
                  ? "text-muted-foreground"
                  : "text-muted-foreground/50"
            }`}
          >
            <span
              className={`h-5 w-5 rounded-full flex items-center justify-center text-[10px] border ${
                index === step
                  ? "border-primary bg-primary text-primary-foreground"
                  : index < step
                    ? "border-muted-foreground/40 bg-muted"
                    : "border-muted-foreground/20"
              }`}
            >
              {index + 1}
            </span>
            {label}
          </div>
          {index < STEPS.length - 1 && (
            <div className="w-6 h-px bg-border" />
          )}
        </div>
      ))}
    </div>
  );
}

function SpineStep(props: {
  spineType: SpineType;
  onSpineTypeChange: (value: SpineType) => void;
  spineTable: string;
  onSpineTableChange: (value: string) => void;
  spineSql: string;
  onSpineSqlChange: (value: string) => void;
  timestampColumn: string;
  onTimestampColumnChange: (value: string) => void;
  columns: SchemaColumn[] | null;
  columnsLoading: boolean;
}) {
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        The spine defines your label rows: entity keys, an observation
        timestamp, and any label columns. Features are joined as of each
        row&apos;s own timestamp.
      </p>

      <RadioGroup
        value={props.spineType}
        onValueChange={(value) => props.onSpineTypeChange(value as SpineType)}
        className="flex gap-6"
      >
        <div className="flex items-center space-x-2">
          <RadioGroupItem value="table" id="spine-table" />
          <Label htmlFor="spine-table">Existing table</Label>
        </div>
        <div className="flex items-center space-x-2">
          <RadioGroupItem value="sql" id="spine-sql" />
          <Label htmlFor="spine-sql">SQL query</Label>
        </div>
      </RadioGroup>

      {props.spineType === "table" ? (
        <div className="space-y-2">
          <Label>Spine table</Label>
          <div className="flex gap-2">
            <Input
              value={props.spineTable}
              onChange={(event) => props.onSpineTableChange(event.target.value)}
              placeholder="catalog.namespace.table"
              className="font-mono"
            />
            <CatalogPickerPopover onSelect={props.onSpineTableChange} />
          </div>
        </div>
      ) : (
        <div className="space-y-2">
          <Label>Spine SQL</Label>
          <Textarea
            value={props.spineSql}
            onChange={(event) => props.onSpineSqlChange(event.target.value)}
            placeholder="SELECT customer_id, obs_date AS spine_ts, churned FROM labels.churn_obs"
            className="font-mono text-xs min-h-28"
          />
        </div>
      )}

      <div className="space-y-2">
        <Label>Timestamp column</Label>
        {props.columns?.length ? (
          <Select
            value={props.timestampColumn || undefined}
            onValueChange={props.onTimestampColumnChange}
          >
            <SelectTrigger className="w-72 font-mono">
              <SelectValue placeholder="Select timestamp column" />
            </SelectTrigger>
            <SelectContent>
              {props.columns.some((c) => isTemporal(c.type)) && (
                <SelectGroup>
                  <SelectLabel>Time columns</SelectLabel>
                  {props.columns
                    .filter((c) => isTemporal(c.type))
                    .map((c) => (
                      <SelectItem key={c.name} value={c.name}>
                        <span className="font-mono text-sm">{c.name}</span>
                        <span className="ml-2 text-xs text-muted-foreground">{c.type}</span>
                      </SelectItem>
                    ))}
                </SelectGroup>
              )}
              {props.columns.some((c) => !isTemporal(c.type)) && (
                <SelectGroup>
                  <SelectLabel>Other columns</SelectLabel>
                  {props.columns
                    .filter((c) => !isTemporal(c.type))
                    .map((c) => (
                      <SelectItem key={c.name} value={c.name}>
                        <span className="font-mono text-sm">{c.name}</span>
                        <span className="ml-2 text-xs text-muted-foreground">{c.type}</span>
                      </SelectItem>
                    ))}
                </SelectGroup>
              )}
            </SelectContent>
          </Select>
        ) : (
          <Input
            value={props.timestampColumn}
            onChange={(event) => props.onTimestampColumnChange(event.target.value)}
            placeholder={props.columnsLoading ? "Reading columns…" : "e.g. label_ts"}
            className="font-mono w-64"
          />
        )}
        <p className="text-xs text-muted-foreground">
          {props.columnsLoading
            ? "Reading the spine's columns…"
            : "Must be a timestamp or date column of the spine. NULL timestamps are rejected at preview."}
        </p>
      </div>
    </div>
  );
}

function ViewsStep(props: {
  views: FeatureViewSummary[];
  loading: boolean;
  selections: Record<string, ViewSelection>;
  onToggleView: (view: FeatureViewSummary, selected: boolean) => void;
  onToggleColumn: (viewName: string, column: string, checked: boolean) => void;
  /** Register a new feature view on the picked source table. */
  onNewViewFromTable: (tablePath: string) => void;
}) {
  if (props.loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground py-8 justify-center">
        <Loader2 className="h-4 w-4 animate-spin" />
        Loading feature views…
      </div>
    );
  }
  if (props.views.length === 0) {
    return (
      <div className="space-y-3">
        <Alert>
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>
            No feature views registered yet — pick the table holding your
            features to register one (you can create its entity along the way).
          </AlertDescription>
        </Alert>
        <CatalogPickerPopover
          onSelect={props.onNewViewFromTable}
          includeViews={false}
          placeholder="New feature view from table…"
        />
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Pick the feature views to join. Leave all columns unchecked to include
          every column of a view, or check a subset. Missing one? Register a new
          view from its source table — a new entity can be created along the way.
        </p>
        <div className="shrink-0">
          <CatalogPickerPopover
            onSelect={props.onNewViewFromTable}
            includeViews={false}
            placeholder="New feature view…"
          />
        </div>
      </div>
      <ScrollArea className="max-h-[340px]">
        <div className="space-y-2 pr-2">
          {props.views.map((view) => {
            const selection = props.selections[view.name];
            const selected = selection?.selected ?? false;
            return (
              <div key={view.id} className={`border rounded-md p-3 ${selected ? "border-primary/50 bg-accent/30" : ""}`}>
                <div className="flex items-start gap-3">
                  <Checkbox
                    checked={selected}
                    onCheckedChange={(checked) => props.onToggleView(view, checked === true)}
                    className="mt-0.5"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-mono text-sm font-medium">{view.name}</span>
                      <Badge variant="outline" className="text-[10px]">
                        {view.entity}
                      </Badge>
                      <span className="text-xs text-muted-foreground font-mono">
                        {view.table.namespace}.{view.table.name}
                      </span>
                    </div>
                    {selected && (
                      <div className="flex flex-wrap gap-2 mt-2">
                        {view.feature_column_names.map((column) => (
                          <label
                            key={column}
                            className="flex items-center gap-1.5 text-xs font-mono cursor-pointer"
                          >
                            <Checkbox
                              checked={selection?.columns.has(column) ?? false}
                              onCheckedChange={(checked) =>
                                props.onToggleColumn(view.name, column, checked === true)
                              }
                              className="h-3.5 w-3.5"
                            />
                            {column}
                          </label>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </ScrollArea>
    </div>
  );
}

export function WarningList({ warnings }: { warnings: ValidationWarning[] }) {
  if (warnings.length === 0) return null;
  return (
    <div className="space-y-2">
      {warnings.map((warning, index) => (
        <Alert key={`${warning.code}-${index}`} className="border-amber-500/50 text-amber-700 dark:text-amber-400 [&>svg]:text-amber-500">
          <AlertTriangle className="h-4 w-4" />
          <AlertDescription className="text-xs">
            <span className="font-mono font-medium">{warning.code}</span>: {warning.message}
          </AlertDescription>
        </Alert>
      ))}
    </div>
  );
}

function PreviewStep(props: {
  preview: TrainingDatasetPreviewResponse | null;
  loading: boolean;
  errors: string[];
  onRetry: () => void;
}) {
  if (props.loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground py-12 justify-center">
        <Loader2 className="h-4 w-4 animate-spin" />
        Generating point-in-time join and previewing 100 rows…
      </div>
    );
  }
  if (props.errors.length > 0) {
    return (
      <div className="space-y-3">
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>
            <div className="font-medium mb-1">Spine validation failed</div>
            <ul className="list-disc pl-4 space-y-0.5 text-xs">
              {props.errors.map((error, index) => (
                <li key={index}>{error}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
        <Button size="sm" variant="outline" onClick={props.onRetry}>
          Retry preview
        </Button>
      </div>
    );
  }
  if (!props.preview) return null;

  const { preview } = props;
  const columns = preview.schema.map((field) => field.name);
  const rowIndexes = Array.from(
    { length: Math.min(preview.row_count, 100) },
    (_, index) => index
  );

  return (
    <div className="space-y-3">
      <WarningList warnings={preview.warnings} />
      <div className="text-xs text-muted-foreground">
        Previewing {preview.row_count} row{preview.row_count === 1 ? "" : "s"} via
        the exact generated SQL (leakage-safe).
      </div>
      <div className="border rounded-md overflow-auto max-h-[300px]">
        <table className="text-xs w-full">
          <thead className="bg-muted sticky top-0">
            <tr>
              {columns.map((column) => (
                <th key={column} className="px-2 py-1.5 text-left font-mono whitespace-nowrap">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rowIndexes.map((rowIndex) => (
              <tr key={rowIndex} className="border-t">
                {columns.map((column) => (
                  <td key={column} className="px-2 py-1 font-mono whitespace-nowrap">
                    {formatCell(preview.data[column]?.[rowIndex])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function OutputStep(props: {
  name: string;
  onNameChange: (value: string) => void;
  namespace: string;
  onNamespaceChange: (value: string) => void;
  table: string;
  onTableChange: (value: string) => void;
  errors: string[];
}) {
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        The dataset always lands as an Iceberg table — it stays inside lineage
        and snapshot-pin machinery. Downloads read the landed table.
      </p>
      {props.errors.length > 0 && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription className="text-xs">
            <ul className="list-disc pl-4 space-y-0.5">
              {props.errors.map((error, index) => (
                <li key={index}>{error}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <div className="space-y-2">
        <Label>Dataset name</Label>
        <Input
          value={props.name}
          onChange={(event) => props.onNameChange(event.target.value)}
          placeholder="churn_training_2026_07"
          className="font-mono w-96"
        />
        <p className="text-xs text-muted-foreground">
          Lowercase letters, numbers, underscores; starts with a letter.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-3 max-w-xl">
        <div className="space-y-2">
          <Label>Output namespace</Label>
          <Input
            value={props.namespace}
            onChange={(event) => props.onNamespaceChange(event.target.value)}
            placeholder="ml.datasets"
            className="font-mono"
          />
        </div>
        <div className="space-y-2">
          <Label>Output table</Label>
          <Input
            value={props.table}
            onChange={(event) => props.onTableChange(event.target.value)}
            placeholder="churn_training_2026_07"
            className="font-mono"
          />
        </div>
      </div>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <Database className="h-3.5 w-3.5" />
        Snapshot pins are captured automatically at build for exact
        reproducibility.
      </div>
    </div>
  );
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "∅";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
