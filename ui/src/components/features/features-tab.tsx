"use client";

/**
 * Features Tab (main navigation)
 * Left: entity list. Right: selected-entity detail with its feature views.
 * Entities are named join keys; feature views annotate tables you already own.
 */

import { useState, useEffect, useCallback, useRef } from "react";
import { AlertCircle, Boxes, KeyRound, Plus, Table2, Trash2 } from "lucide-react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import {
  deleteFeatureEntity,
  getFeatureEntity,
  listFeatureEntities,
  parseFeatureApiError,
} from "@/lib/api/features";
import type { Entity, EntityDetail } from "@/types/features";
import { DatasetWizardDialog } from "./dataset-wizard-dialog";
import { EntityCreateDialog } from "./entity-create-dialog";
import { formatTtl } from "./format";
import { RegisterViewForEntityDialog } from "./register-view-for-entity";
import { TrainingDatasetsPanel } from "./training-datasets-panel";

export function FeaturesTab() {
  const [section, setSection] = useState<"entities" | "datasets">("entities");

  return (
    <div className="flex flex-col gap-4 h-full">
      <div className="flex items-center gap-1 rounded-lg bg-muted p-1 w-fit flex-shrink-0">
        <button
          onClick={() => setSection("entities")}
          className={`px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
            section === "entities"
              ? "bg-background shadow-sm"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          Entities
        </button>
        <button
          onClick={() => setSection("datasets")}
          className={`px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
            section === "datasets"
              ? "bg-background shadow-sm"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          Training Datasets
        </button>
      </div>
      <div className="flex-1 min-h-0">
        {section === "entities" ? <EntitiesSection /> : <TrainingDatasetsPanel />}
      </div>
    </div>
  );
}

function EntitiesSection() {
  const [entities, setEntities] = useState<Entity[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  // Guards stale async responses after a rapid entity switch.
  const selectionRef = useRef<string | null>(null);
  // Client cache (stale-while-revalidate): cached details render instantly
  // on reselect; a background refresh keeps them current. Entries carry
  // candidates once their scan has completed at least once.
  const detailCache = useRef<Map<string, EntityDetail>>(new Map());
  const candidatesKnown = useRef<Set<string>>(new Set());

  const [createOpen, setCreateOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // Register-feature-view / new-training-dataset flows for the selected entity
  const [registerOpen, setRegisterOpen] = useState(false);
  const [registerTable, setRegisterTable] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [wizardViews, setWizardViews] = useState<string[]>([]);

  /** Fetch fast detail + candidates for one entity, updating cache and —
   * when it is still the selection — the visible panel. */
  const loadEntity = useCallback(async (name: string) => {
    const fast = await getFeatureEntity(name);
    if (fast.error) {
      if (selectionRef.current === name && !detailCache.current.get(name)) {
        setDetailError(parseFeatureApiError(fast.error).join("; "));
        setDetailLoading(false);
        setCandidatesLoading(false);
      }
      return;
    }
    if (fast.data) {
      const known = candidatesKnown.current.has(name);
      const previous = detailCache.current.get(name);
      const merged: EntityDetail = known && previous
        ? {
            ...fast.data,
            candidate_tables: previous.candidate_tables,
            candidate_scan_truncated: previous.candidate_scan_truncated,
          }
        : fast.data;
      detailCache.current.set(name, merged);
      if (selectionRef.current === name) {
        setDetail(merged);
        setDetailLoading(false);
      }
    }

    // Candidate scan streams in afterwards (server-side result cache makes
    // repeats cheap; the first scan also warms it for everyone).
    const full = await getFeatureEntity(name, true);
    if (full.data) {
      const { candidate_tables, candidate_scan_truncated } = full.data;
      candidatesKnown.current.add(name);
      const cached = detailCache.current.get(name);
      if (cached) {
        detailCache.current.set(name, {
          ...cached, candidate_tables, candidate_scan_truncated,
        });
      }
      if (selectionRef.current === name) {
        setDetail((current) =>
          current && current.name === name
            ? { ...current, candidate_tables, candidate_scan_truncated }
            : current
        );
      }
    }
    if (selectionRef.current === name) {
      setCandidatesLoading(false);
    }
  }, []);

  const fetchEntities = useCallback(async () => {
    setListLoading(true);
    setListError(null);
    const result = await listFeatureEntities();
    if (result.error) {
      setListError(parseFeatureApiError(result.error).join("; "));
    } else if (result.data) {
      setEntities(result.data.entities);
      // Prefetch the first entity — the overwhelmingly likely first click —
      // so its panel paints from cache instantly.
      const first = result.data.entities[0];
      if (first && !detailCache.current.has(first.name)) {
        loadEntity(first.name);
      }
    }
    setListLoading(false);
  }, [loadEntity]);

  useEffect(() => {
    fetchEntities();
  }, [fetchEntities]);

  const selectEntity = useCallback(async (name: string) => {
    selectionRef.current = name;
    setSelectedName(name);
    setDetailError(null);
    setDeleteError(null);

    const cached = detailCache.current.get(name);
    if (cached) {
      // stale-while-revalidate: paint instantly, refresh in background
      setDetail(cached);
      setDetailLoading(false);
      setCandidatesLoading(!candidatesKnown.current.has(name));
    } else {
      setDetail(null);
      setDetailLoading(true);
      setCandidatesLoading(true);
    }
    loadEntity(name);
  }, [loadEntity]);

  async function handleDelete() {
    if (!selectedName) return;
    setDeleting(true);
    setDeleteError(null);

    const result = await deleteFeatureEntity(selectedName);
    setDeleting(false);
    setDeleteOpen(false);

    if (result.error) {
      // 409 (views still reference the entity) and other errors surface here
      setDeleteError(parseFeatureApiError(result.error).join("; "));
      return;
    }

    toast.success(`Entity "${selectedName}" deleted`);
    detailCache.current.delete(selectedName);
    candidatesKnown.current.delete(selectedName);
    setSelectedName(null);
    setDetail(null);
    fetchEntities();
  }

  function handleCreated() {
    fetchEntities();
  }

  function handleRegisterView(tablePath?: string) {
    setRegisterTable(tablePath ?? null);
    setRegisterOpen(true);
  }

  function handleNewDataset() {
    setWizardViews(detail?.feature_views.map((view) => view.name) ?? []);
    setWizardOpen(true);
  }

  function handleViewRegistered() {
    if (selectedName) loadEntity(selectedName);
    fetchEntities(); // refresh per-entity view counts in the list
  }

  function handleDatasetStarted() {
    if (selectedName) loadEntity(selectedName);
  }

  return (
    <div className="flex gap-6 h-full">
      {/* Entity list */}
      <Card className="w-72 lg:w-80 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <Boxes className="h-5 w-5" />
              Features
            </CardTitle>
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4 mr-1" />
              New Entity
            </Button>
          </div>
          <CardDescription>Entities and their feature views</CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          <ScrollArea className="h-full">
            {listLoading ? (
              <EntityListSkeleton />
            ) : listError ? (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription className="text-xs">{listError}</AlertDescription>
              </Alert>
            ) : entities.length === 0 ? (
              <EmptyState onCreate={() => setCreateOpen(true)} />
            ) : (
              <div className="space-y-1">
                {entities.map((entity) => (
                  <button
                    key={entity.id}
                    onClick={() => selectEntity(entity.name)}
                    className={`w-full px-3 py-2 rounded text-left ${
                      selectedName === entity.name
                        ? "bg-primary text-primary-foreground"
                        : "hover:bg-accent"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium flex items-center gap-1.5 min-w-0">
                        <KeyRound className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{entity.name}</span>
                      </span>
                      <Badge variant="secondary" className="text-[10px] shrink-0">
                        {entity.feature_view_count} view
                        {entity.feature_view_count === 1 ? "" : "s"}
                      </Badge>
                    </div>
                    <div className="flex flex-wrap gap-1 mt-1.5">
                      {entity.key_columns.map((key) => (
                        <Badge
                          key={key}
                          variant="outline"
                          className={`text-[10px] font-mono ${
                            selectedName === entity.name ? "border-primary-foreground/40" : ""
                          }`}
                        >
                          {key}
                        </Badge>
                      ))}
                    </div>
                    <div
                      className={`text-xs mt-1 ${
                        selectedName === entity.name
                          ? "text-primary-foreground/70"
                          : "text-muted-foreground"
                      }`}
                    >
                      by {entity.created_by}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </ScrollArea>
        </CardContent>
      </Card>

      {/* Entity detail */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <KeyRound className="h-5 w-5" />
              {selectedName ?? "Select an entity"}
            </CardTitle>
            {selectedName && detail && (
              <Button
                variant="outline"
                size="sm"
                className="text-destructive hover:text-destructive"
                onClick={() => setDeleteOpen(true)}
              >
                <Trash2 className="h-4 w-4 mr-1" />
                Delete Entity
              </Button>
            )}
          </div>
          <CardDescription>
            {selectedName
              ? `Features and agent context for ${selectedName}`
              : "Select an entity from the list to view its details"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {deleteError && (
            <Alert variant="destructive" className="mb-4">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription className="text-xs">{deleteError}</AlertDescription>
            </Alert>
          )}

          {!selectedName ? (
            <div className="text-center py-12 text-muted-foreground text-sm max-w-md mx-auto">
              Entities are named join keys; feature views annotate tables you
              already own — the datalake stays the single copy of the data.
            </div>
          ) : detailLoading ? (
            <div className="space-y-3">
              <Skeleton className="h-6 w-64" />
              <Skeleton className="h-4 w-96" />
              <Skeleton className="h-40 w-full" />
            </div>
          ) : detailError ? (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription className="text-xs">{detailError}</AlertDescription>
            </Alert>
          ) : detail ? (
            <EntityDetailPanel
              detail={detail}
              candidatesLoading={candidatesLoading}
              onRegisterView={handleRegisterView}
              onNewDataset={handleNewDataset}
            />
          ) : null}
        </CardContent>
      </Card>

      <EntityCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onSuccess={handleCreated}
      />

      {selectedName && detail && (
        <RegisterViewForEntityDialog
          open={registerOpen}
          onOpenChange={setRegisterOpen}
          entityName={selectedName}
          candidateTables={detail.candidate_tables}
          initialTable={registerTable}
          onSuccess={handleViewRegistered}
        />
      )}

      <DatasetWizardDialog
        open={wizardOpen}
        onOpenChange={setWizardOpen}
        onSuccess={handleDatasetStarted}
        initialViews={wizardViews}
      />

      <AlertDialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete entity &quot;{selectedName}&quot;?</AlertDialogTitle>
            <AlertDialogDescription>
              This removes the entity from the feature registry. Deletion fails
              if any feature views still reference it. No table data is affected.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              disabled={deleting}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {deleting ? "Deleting..." : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function EntityDetailPanel({
  detail,
  candidatesLoading = false,
  onRegisterView,
  onNewDataset,
}: {
  detail: EntityDetail;
  candidatesLoading?: boolean;
  /** Opens the register-feature-view flow, optionally with a table preselected. */
  onRegisterView: (tablePath?: string) => void;
  onNewDataset: () => void;
}) {
  return (
    <div className="space-y-6">
      {detail.description && (
        <div>
          <h4 className="font-medium mb-2">Description</h4>
          <p className="text-sm text-muted-foreground">{detail.description}</p>
        </div>
      )}

      <div>
        <h4 className="font-medium mb-2">Key Columns (ordered)</h4>
        <div className="flex flex-wrap gap-1.5">
          {detail.key_columns.map((key, index) => (
            <Badge key={key} variant="secondary" className="text-xs font-mono">
              {index + 1}. {key}
            </Badge>
          ))}
        </div>
      </div>

      <div className="space-y-2 text-sm">
        <div className="flex gap-2">
          <span className="text-muted-foreground w-24">Created by:</span>
          <span>{detail.created_by}</span>
        </div>
        <div className="flex gap-2">
          <span className="text-muted-foreground w-24">Created:</span>
          <span>{new Date(detail.created_at).toLocaleString()}</span>
        </div>
      </div>

      <div>
        <div className="flex items-center justify-between mb-3">
          <h4 className="font-medium flex items-center gap-2">
            <Boxes className="h-4 w-4" />
            Feature Views ({detail.feature_views.length})
          </h4>
          <Button size="sm" variant="outline" onClick={() => onRegisterView()}>
            <Plus className="h-4 w-4 mr-1" />
            Register Feature View
          </Button>
        </div>
        {detail.feature_views.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No feature views reference this entity yet. Register one here, or
            from a table&apos;s Features tab in the Neutron catalog.
          </p>
        ) : (
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Name</th>
                  <th className="px-4 py-2 text-left font-medium">Table</th>
                  <th className="px-4 py-2 text-left font-medium">Event Time</th>
                  <th className="px-4 py-2 text-left font-medium">Features</th>
                  <th className="px-4 py-2 text-left font-medium">TTL</th>
                  <th className="px-4 py-2 text-left font-medium">Owner</th>
                </tr>
              </thead>
              <tbody>
                {detail.feature_views.map((view) => (
                  <tr key={view.id} className="border-t">
                    <td className="px-4 py-2 font-mono">{view.name}</td>
                    <td className="px-4 py-2 font-mono text-xs">
                      <span className="flex items-center gap-1.5">
                        <Table2 className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                        {view.table.namespace}.{view.table.name}
                      </span>
                    </td>
                    <td className="px-4 py-2 font-mono text-xs">{view.event_time_column}</td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{view.feature_column_names.length}</Badge>
                    </td>
                    <td className="px-4 py-2 text-xs">{formatTtl(view.ttl_seconds)}</td>
                    <td className="px-4 py-2 text-xs">{view.owner || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div>
        <div className="flex items-center justify-between mb-3">
          <h4 className="font-medium">
            Training Datasets ({detail.training_datasets.length})
          </h4>
          <Button
            size="sm"
            variant="outline"
            onClick={onNewDataset}
            disabled={detail.feature_views.length === 0}
            title={
              detail.feature_views.length === 0
                ? "Register a feature view first — datasets join feature views onto a spine."
                : undefined
            }
          >
            <Plus className="h-4 w-4 mr-1" />
            New Training Dataset
          </Button>
        </div>
        {detail.training_datasets.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No training datasets use this entity&apos;s feature views yet.
            {detail.feature_views.length > 0 &&
              " Build one — the wizard preselects this entity's views."}
          </p>
        ) : (
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Name</th>
                  <th className="px-4 py-2 text-left font-medium">Output Table</th>
                  <th className="px-4 py-2 text-left font-medium">Status</th>
                  <th className="px-4 py-2 text-left font-medium">Rows</th>
                  <th className="px-4 py-2 text-left font-medium">Created</th>
                </tr>
              </thead>
              <tbody>
                {detail.training_datasets.map((dataset) => (
                  <tr key={dataset.id} className="border-t">
                    <td className="px-4 py-2 font-mono text-xs">{dataset.name}</td>
                    <td className="px-4 py-2 font-mono text-xs">
                      {dataset.output.namespace}.{dataset.output.table}
                    </td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary" className="text-[10px]">
                        {dataset.status}
                      </Badge>
                    </td>
                    <td className="px-4 py-2 text-xs">
                      {dataset.row_count?.toLocaleString() ?? "—"}
                    </td>
                    <td className="px-4 py-2 text-xs">
                      {new Date(dataset.created_at).toLocaleDateString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {candidatesLoading && (
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className="h-3 w-3 rounded-full border-2 border-muted-foreground/40 border-t-transparent animate-spin" />
          Scanning the catalog for candidate tables…
        </div>
      )}

      {!candidatesLoading && detail.candidate_tables.length > 0 && (
        <div>
          <h4 className="font-medium mb-2">
            Candidate Tables ({detail.candidate_tables.length}
            {detail.candidate_scan_truncated ? "+, partial scan" : ""})
          </h4>
          <p className="text-xs text-muted-foreground mb-2">
            These tables share every key column of this entity but aren&apos;t
            registered as feature views yet — click one to register it.
          </p>
          <div className="flex flex-wrap gap-1.5">
            {detail.candidate_tables.map((table) => (
              <button
                key={table}
                type="button"
                onClick={() => onRegisterView(table)}
                className="cursor-pointer"
                aria-label={`Register ${table} as a feature view`}
              >
                <Badge
                  variant="outline"
                  className="text-xs font-mono hover:bg-accent hover:border-primary/50"
                >
                  <Table2 className="h-3 w-3 mr-1" />
                  {table}
                </Badge>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function EmptyState({ onCreate }: { onCreate: () => void }) {
  return (
    <div className="text-center py-8 px-2 space-y-3">
      <Boxes className="h-8 w-8 text-muted-foreground mx-auto" />
      <p className="text-sm font-medium">No entities yet</p>
      <p className="text-xs text-muted-foreground">
        Entities are named join keys; feature views annotate tables you already
        own — the datalake stays the single copy of the data.
      </p>
      <Button size="sm" variant="outline" onClick={onCreate}>
        <Plus className="h-4 w-4 mr-1" />
        Create your first entity
      </Button>
    </div>
  );
}

function EntityListSkeleton() {
  return (
    <div className="space-y-2">
      {Array.from({ length: 4 }, (_, i) => (
        <div key={i} className="px-3 py-2 space-y-2">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-3 w-44" />
        </div>
      ))}
    </div>
  );
}
