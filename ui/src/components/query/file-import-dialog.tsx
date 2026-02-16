"use client";

import { useState, useEffect, useCallback } from "react";
import { Loader2, Plus, AlertCircle } from "lucide-react";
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
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ScrollArea, ScrollBar } from "@/components/ui/scroll-area";
import { previewFile, bulkIngest, createNamespace, getCatalogTree } from "@/lib/api";
import type { CatalogTree } from "./types";

const NAME_PATTERN = /^[a-z][a-z0-9_]*$/;

function getFileExtension(file: File): string {
  const parts = file.name.split(".");
  return parts.length > 1 ? parts.pop()!.toLowerCase() : "";
}

function getFileType(ext: string): string {
  if (ext === "csv" || ext === "tsv") return "csv";
  if (ext === "parquet") return "parquet";
  if (ext === "arrow" || ext === "feather") return "arrow";
  return "csv";
}

function deriveTableName(filename: string): string {
  const name = filename.split(".").slice(0, -1).join("_") || filename;
  return name
    .toLowerCase()
    .replace(/[^a-z0-9_]/g, "_")
    .replace(/^(\d)/, "t_$1")
    .replace(/_+/g, "_")
    .replace(/^_|_$/g, "");
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

interface FileImportDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: File | null;
  onImportComplete: (tableIdentifier: string, rowCount: number) => void;
}

interface PreviewData {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  total_rows: number;
  preview_rows: number;
}

export function FileImportDialog({
  open,
  onOpenChange,
  file,
  onImportComplete,
}: FileImportDialogProps) {
  // Preview state
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  // Catalog tree state
  const [tree, setTree] = useState<CatalogTree>({});
  const [treeLoading, setTreeLoading] = useState(false);

  // Target configuration
  const [catalog, setCatalog] = useState("");
  const [namespace, setNamespace] = useState("");
  const [tableName, setTableName] = useState("");
  const [creatingNamespace, setCreatingNamespace] = useState(false);
  const [newNamespaceName, setNewNamespaceName] = useState("");
  const [namespaceError, setNamespaceError] = useState<string | null>(null);

  // CSV options
  const [delimiter, setDelimiter] = useState(",");

  // Import state
  const [importing, setImporting] = useState(false);
  const [creatingNs, setCreatingNs] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  const ext = file ? getFileExtension(file) : "";
  const fileType = ext ? getFileType(ext) : "";
  const isCsv = fileType === "csv";

  // Load catalog tree and preview when file changes
  useEffect(() => {
    if (!file || !open) return;

    setPreview(null);
    setPreviewError(null);
    setImportError(null);
    setCreatingNamespace(false);
    setNewNamespaceName("");
    setNamespaceError(null);

    const fileExt = getFileExtension(file);
    const type = getFileType(fileExt);
    const defaultDelimiter = fileExt === "tsv" ? "\t" : ",";
    setDelimiter(defaultDelimiter);
    setTableName(deriveTableName(file.name));

    // Load preview
    setPreviewLoading(true);
    previewFile(file, type, 10, defaultDelimiter)
      .then((result) => {
        if (result.error) {
          setPreviewError(typeof result.error === "string" ? result.error : "Preview failed");
        } else if (result.data) {
          setPreview(result.data as PreviewData);
        }
      })
      .catch(() => {
        setPreviewError("Failed to load preview");
      })
      .finally(() => {
        setPreviewLoading(false);
      });

    // Load catalog tree
    setTreeLoading(true);
    getCatalogTree()
      .then((result) => {
        if (result.data) {
          const catalogTree: CatalogTree = {};
          for (const [cat, data] of Object.entries(result.data.tree)) {
            catalogTree[cat] = { namespaces: {} };
            for (const [ns, nsData] of Object.entries(data.namespaces)) {
              catalogTree[cat].namespaces[ns] = {
                ...nsData,
                views: [],
              };
            }
          }
          setTree(catalogTree);

          // Auto-select first catalog
          const catalogs = Object.keys(catalogTree);
          if (catalogs.length > 0) {
            setCatalog(catalogs[0]);
            // Auto-select first sandbox namespace
            const sandboxNs = Object.entries(catalogTree[catalogs[0]].namespaces)
              .filter(([, ns]) => ns.quality === "sandbox")
              .map(([name]) => name);
            if (sandboxNs.length > 0) {
              setNamespace(sandboxNs[0]);
            } else {
              setNamespace("");
            }
          }
        }
      })
      .finally(() => {
        setTreeLoading(false);
      });
  }, [file, open]);

  // Re-fetch preview when delimiter changes (CSV only)
  const handleDelimiterChange = useCallback(
    (newDelimiter: string) => {
      setDelimiter(newDelimiter);
      if (!file || fileType !== "csv") return;

      setPreviewLoading(true);
      setPreviewError(null);
      previewFile(file, "csv", 10, newDelimiter)
        .then((result) => {
          if (result.error) {
            setPreviewError(typeof result.error === "string" ? result.error : "Preview failed");
          } else if (result.data) {
            setPreview(result.data as PreviewData);
          }
        })
        .catch(() => {
          setPreviewError("Failed to load preview");
        })
        .finally(() => {
          setPreviewLoading(false);
        });
    },
    [file, fileType]
  );

  // Get sandbox namespaces for selected catalog
  const sandboxNamespaces = catalog && tree[catalog]
    ? Object.entries(tree[catalog].namespaces)
        .filter(([, ns]) => ns.quality === "sandbox")
        .map(([name]) => name)
    : [];

  const catalogOptions = Object.keys(tree);

  // Handle creating a new namespace
  async function handleCreateNamespace() {
    if (!newNamespaceName.trim()) return;

    const name = newNamespaceName.trim();
    if (!NAME_PATTERN.test(name)) {
      setNamespaceError("Must start with a letter, lowercase alphanumeric and underscores only");
      return;
    }

    setNamespaceError(null);
    setCreatingNs(true);

    const result = await createNamespace(catalog, name, "sandbox");
    setCreatingNs(false);

    if (result.error) {
      setNamespaceError(typeof result.error === "string" ? result.error : "Failed to create namespace");
    } else {
      // Add to local tree
      setTree((prev) => ({
        ...prev,
        [catalog]: {
          ...prev[catalog],
          namespaces: {
            ...prev[catalog].namespaces,
            [name]: { tables: [], views: [], quality: "sandbox" as const },
          },
        },
      }));
      setNamespace(name);
      setCreatingNamespace(false);
      setNewNamespaceName("");
    }
  }

  // Handle import
  async function handleImport() {
    if (!file || !catalog || !namespace || !tableName) return;

    if (!NAME_PATTERN.test(tableName)) {
      setImportError("Table name must start with a letter, lowercase alphanumeric and underscores only");
      return;
    }

    setImporting(true);
    setImportError(null);

    // Rename file to match desired table name with original extension
    const renamedFile = new File([file], `${tableName}.${ext}`, { type: file.type });

    const result = await bulkIngest([renamedFile], catalog, namespace, "sandbox");
    setImporting(false);

    if (result.error) {
      setImportError(typeof result.error === "string" ? result.error : "Import failed");
      return;
    }

    if (result.data) {
      const imported = result.data.imported?.[0];
      if (imported) {
        onImportComplete(imported.table ?? `${catalog}.${namespace}.${tableName}`, imported.rows ?? 0);
      } else if (result.data.errors?.length > 0) {
        setImportError(result.data.errors[0].error ?? "Import failed");
      } else {
        onImportComplete(`${catalog}.${namespace}.${tableName}`, 0);
      }
    }
  }

  const isValid = catalog && namespace && tableName && NAME_PATTERN.test(tableName);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[640px] max-h-[90vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>Import File</DialogTitle>
          <DialogDescription>Create an Iceberg table from your file</DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-y-auto space-y-4 py-2">
          {/* File info */}
          {file && (
            <div className="flex items-center justify-between">
              <div className="text-sm">
                <span className="font-medium">{file.name}</span>
                <span className="text-muted-foreground ml-2">({formatFileSize(file.size)})</span>
              </div>
              <Badge variant="secondary" className="bg-purple-500/15 text-purple-500">
                Sandbox
              </Badge>
            </div>
          )}

          {file && file.size > 100 * 1024 * 1024 && (
            <Alert>
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>
                Large file — import may take a moment
              </AlertDescription>
            </Alert>
          )}

          {/* Preview loading */}
          {previewLoading && (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
              <span className="ml-2 text-sm text-muted-foreground">Loading preview...</span>
            </div>
          )}

          {/* Preview error */}
          {previewError && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{previewError}</AlertDescription>
            </Alert>
          )}

          {/* Schema preview */}
          {preview && (
            <>
              <div className="space-y-1.5">
                <Label className="text-xs text-muted-foreground font-medium">Schema Preview</Label>
                <ScrollArea className="w-full whitespace-nowrap">
                  <div className="flex gap-1.5 pb-2">
                    {preview.schema.map((col) => (
                      <Badge key={col.name} variant="secondary" className="text-xs font-mono shrink-0">
                        {col.name} ({col.type})
                      </Badge>
                    ))}
                  </div>
                  <ScrollBar orientation="horizontal" />
                </ScrollArea>
              </div>

              {/* Data preview */}
              <div className="space-y-1.5">
                <Label className="text-xs text-muted-foreground font-medium">
                  Data Preview ({preview.preview_rows} of {preview.total_rows.toLocaleString()} rows)
                </Label>
                <div className="border rounded max-h-48 overflow-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b bg-muted/50">
                        {preview.schema.map((col) => (
                          <th
                            key={col.name}
                            className="px-2 py-1.5 text-left font-medium whitespace-nowrap"
                          >
                            {col.name}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {Array.from({ length: preview.preview_rows }).map((_, rowIdx) => (
                        <tr key={rowIdx} className="border-b last:border-0">
                          {preview.schema.map((col) => (
                            <td
                              key={col.name}
                              className="px-2 py-1 font-mono whitespace-nowrap max-w-[200px] truncate"
                            >
                              {String(preview.data[col.name]?.[rowIdx] ?? "")}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}

          {/* Target configuration */}
          <div className="space-y-3">
            <Label className="text-xs text-muted-foreground font-medium">Target</Label>

            {/* Catalog */}
            <div className="grid grid-cols-[100px_1fr] items-center gap-2">
              <Label className="text-sm">Catalog</Label>
              <Select value={catalog} onValueChange={(v) => {
                setCatalog(v);
                // Reset namespace when catalog changes
                const sandboxNs = tree[v]
                  ? Object.entries(tree[v].namespaces)
                      .filter(([, ns]) => ns.quality === "sandbox")
                      .map(([name]) => name)
                  : [];
                setNamespace(sandboxNs[0] ?? "");
                setCreatingNamespace(false);
              }}>
                <SelectTrigger className="h-9">
                  <SelectValue placeholder={treeLoading ? "Loading..." : "Select catalog"} />
                </SelectTrigger>
                <SelectContent>
                  {catalogOptions.map((cat) => (
                    <SelectItem key={cat} value={cat}>
                      {cat}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Namespace */}
            <div className="grid grid-cols-[100px_1fr] items-center gap-2">
              <Label className="text-sm">Namespace</Label>
              {creatingNamespace ? (
                <div className="space-y-1">
                  <div className="flex gap-2">
                    <Input
                      value={newNamespaceName}
                      onChange={(e) => {
                        setNewNamespaceName(e.target.value.toLowerCase());
                        setNamespaceError(null);
                      }}
                      placeholder="new_namespace"
                      className="h-9 text-sm font-mono"
                    />
                    <Button
                      size="sm"
                      onClick={handleCreateNamespace}
                      disabled={!newNamespaceName.trim() || creatingNs}
                    >
                      {creatingNs ? <Loader2 className="h-4 w-4 animate-spin" /> : "Create"}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setCreatingNamespace(false);
                        setNewNamespaceName("");
                        setNamespaceError(null);
                      }}
                    >
                      Cancel
                    </Button>
                  </div>
                  {namespaceError && (
                    <p className="text-xs text-destructive">{namespaceError}</p>
                  )}
                </div>
              ) : (
                <div className="flex gap-2">
                  <Select value={namespace} onValueChange={setNamespace}>
                    <SelectTrigger className="h-9">
                      <SelectValue placeholder={
                        sandboxNamespaces.length === 0
                          ? "No sandbox namespaces"
                          : "Select namespace"
                      } />
                    </SelectTrigger>
                    <SelectContent>
                      {sandboxNamespaces.map((ns) => (
                        <SelectItem key={ns} value={ns}>
                          {ns}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setCreatingNamespace(true)}
                    className="shrink-0"
                  >
                    <Plus className="h-4 w-4 mr-1" />
                    New
                  </Button>
                </div>
              )}
            </div>

            {/* Table name */}
            <div className="grid grid-cols-[100px_1fr] items-center gap-2">
              <Label className="text-sm">Table Name</Label>
              <Input
                value={tableName}
                onChange={(e) => setTableName(e.target.value.toLowerCase())}
                placeholder="table_name"
                className="h-9 text-sm font-mono"
              />
            </div>
            {tableName && !NAME_PATTERN.test(tableName) && (
              <p className="text-xs text-destructive ml-[108px]">
                Must start with a letter, lowercase alphanumeric and underscores only
              </p>
            )}
          </div>

          {/* CSV options */}
          {isCsv && (
            <div className="space-y-3">
              <Label className="text-xs text-muted-foreground font-medium">CSV Options</Label>

              <div className="grid grid-cols-[100px_1fr] items-center gap-2">
                <Label className="text-sm">Delimiter</Label>
                <Select value={delimiter} onValueChange={handleDelimiterChange}>
                  <SelectTrigger className="h-9">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value=",">, (comma)</SelectItem>
                    <SelectItem value={"\t"}>\t (tab)</SelectItem>
                    <SelectItem value="|">| (pipe)</SelectItem>
                    <SelectItem value=";">; (semicolon)</SelectItem>
                  </SelectContent>
                </Select>
              </div>

            </div>
          )}

          {/* Import error */}
          {importError && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{importError}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={importing}>
            Cancel
          </Button>
          <Button onClick={handleImport} disabled={!isValid || importing || previewLoading}>
            {importing ? (
              <>
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                Importing...
              </>
            ) : (
              "Import & Query"
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
