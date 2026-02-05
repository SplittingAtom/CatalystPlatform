"use client";

import { useState, useCallback } from "react";
import {
  Upload,
  FileUp,
  AlertCircle,
  CheckCircle,
  X,
  FileText,
  Loader2,
  Layers,
  Files,
  Plus,
  TableIcon,
} from "lucide-react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  bulkPreview,
  bulkIngest,
  bulkMergeIngest,
  BulkPreviewItem,
  BulkImportResult,
  BulkMergeResult,
  logWorkload,
} from "@/lib/api";
import { TableSelector } from "./table-selector";
import {
  PartitionConfigPanel,
  PartitionFieldConfig,
} from "@/components/shared/partition-config-panel";

export function BulkUpload() {
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<BulkPreviewItem[]>([]);
  const [domain, setDomain] = useState("");
  const [database, setDatabase] = useState("");
  const [partitionFields, setPartitionFields] = useState<PartitionFieldConfig[]>([]);
  const [tableName, setTableName] = useState("");
  const [quality, setQuality] = useState("bronze");
  const [mergeMode, setMergeMode] = useState(false);
  const [appendMode, setAppendMode] = useState(false);
  const [selectedTable, setSelectedTable] = useState("");
  const [loading, setLoading] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<{
    imported: BulkImportResult[];
    errors: BulkImportResult[];
  } | null>(null);
  const [mergeResult, setMergeResult] = useState<BulkMergeResult | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const handleFiles = useCallback(async (selectedFiles: FileList | File[]) => {
    const fileArray = Array.from(selectedFiles).filter((file) => {
      const ext = file.name.split(".").pop()?.toLowerCase();
      return ext === "csv" || ext === "json" || ext === "parquet";
    });

    if (fileArray.length === 0) {
      setError("No valid files selected. Please use CSV, JSON, or Parquet files.");
      return;
    }

    setFiles(fileArray);
    setError(null);
    setResults(null);
    setMergeResult(null);
    setPreviews([]);

    setPreviewLoading(true);
    const result = await bulkPreview(fileArray);
    setPreviewLoading(false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setPreviews(result.data.previews);
    }
  }, []);

  const handleDrag = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragActive(false);

      if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        handleFiles(e.dataTransfer.files);
      }
    },
    [handleFiles]
  );

  const removeFile = useCallback((index: number) => {
    setFiles((prev) => {
      const newFiles = prev.filter((_, i) => i !== index);
      if (newFiles.length === 0) {
        setPreviews([]);
      }
      return newFiles;
    });
    setPreviews((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const handleIngest = async () => {
    if (files.length === 0) {
      setError("Please select files");
      return;
    }

    // Validation based on mode
    if (mergeMode) {
      if (appendMode) {
        if (!selectedTable) {
          setError("Please select a table to append to");
          return;
        }
      } else {
        if (!domain || !database || !tableName) {
          setError("Please fill in database, schema, and table name");
          return;
        }
      }
    } else {
      if (!domain || !database) {
        setError("Please fill in database and schema");
        return;
      }
    }

    setLoading(true);
    setError(null);

    if (mergeMode) {
      let targetDomain: string;
      let targetDatabase: string;
      let targetTable: string;
      let writeMode: "append" | "overwrite";

      if (appendMode) {
        // Parse selected table identifier
        const parts = selectedTable.split(".");
        if (parts.length !== 3) {
          setError("Invalid table identifier");
          setLoading(false);
          return;
        }
        targetDomain = parts[0];
        targetDatabase = parts[1];
        targetTable = parts[2];
        writeMode = "append";
      } else {
        targetDomain = domain;
        targetDatabase = database;
        targetTable = tableName;
        writeMode = "overwrite";
      }

      // Build partition_by for new table creation (not append mode)
      const partition_by = !appendMode && partitionFields.length > 0
        ? partitionFields.map((pf) => ({
            source_column: pf.source_column,
            transform: pf.transform,
            transform_arg: pf.transform_arg,
          }))
        : undefined;

      const result = await bulkMergeIngest(files, targetDomain, targetDatabase, targetTable, quality, writeMode, partition_by);

      setLoading(false);

      if (result.error) {
        setError(result.error);
        logWorkload("ingestion", "bulk_merge_failed", { file_count: files.length, error: result.error });
      } else if (result.data) {
        setMergeResult(result.data);
        setResults(null);
        logWorkload("ingestion", "bulk_merged", {
          domain: targetDomain,
          database: targetDatabase,
          table: result.data.table,
          files_merged: result.data.files_merged,
          total_rows: result.data.total_rows,
          mode: writeMode,
        });
        if (result.data.errors.length === 0) {
          setFiles([]);
          setPreviews([]);
          setPartitionFields([]);
        }
      }
    } else {
      const result = await bulkIngest(files, domain, database, quality);

      setLoading(false);

      if (result.error) {
        setError(result.error);
        logWorkload("ingestion", "bulk_ingest_failed", { file_count: files.length, error: result.error });
      } else if (result.data) {
        setResults({
          imported: result.data.imported,
          errors: result.data.errors,
        });
        setMergeResult(null);
        logWorkload("ingestion", "bulk_ingested", {
          domain,
          database,
          files_imported: result.data.total_tables,
          files_failed: result.data.total_errors,
        });
        if (result.data.total_errors === 0) {
          setFiles([]);
          setPreviews([]);
          setPartitionFields([]);
        }
      }
    }
  };

  const totalRows = previews.reduce((sum, p) => sum + (p.rows || 0), 0);
  const validFiles = previews.filter((p) => !p.error);

  return (
    <div className="flex gap-6 h-full">
      {/* Upload Section */}
      <Card className="w-96 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Upload className="h-5 w-5" />
            Bulk Upload
          </CardTitle>
          <CardDescription>
            Upload multiple files at once. Each file becomes a table.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 flex-1 overflow-auto">
          {/* Drop Zone */}
          <div
            onDragEnter={handleDrag}
            onDragLeave={handleDrag}
            onDragOver={handleDrag}
            onDrop={handleDrop}
            className={`border-2 border-dashed rounded-lg p-8 text-center transition-colors ${
              dragActive
                ? "border-primary bg-primary/5"
                : "border-muted-foreground/25 hover:border-muted-foreground/50"
            }`}
          >
            <input
              type="file"
              id="bulk-file-upload"
              className="hidden"
              accept=".csv,.json,.parquet"
              multiple
              onChange={(e) => {
                if (e.target.files && e.target.files.length > 0) {
                  handleFiles(e.target.files);
                }
              }}
            />
            <label htmlFor="bulk-file-upload" className="cursor-pointer">
              <FileUp className="h-12 w-12 mx-auto mb-4 text-muted-foreground" />
              <p className="text-muted-foreground">
                Drag and drop multiple files here, or click to select
              </p>
              <p className="text-xs text-muted-foreground mt-1">
                CSV, JSON, Parquet supported
              </p>
            </label>
          </div>

          {/* Selected Files List */}
          {files.length > 0 && (
            <div className="space-y-2">
              <div className="text-sm font-medium">
                {files.length} file{files.length !== 1 ? "s" : ""} selected
              </div>
              <div className="max-h-40 overflow-y-auto space-y-1">
                {files.map((file, index) => (
                  <div
                    key={`${file.name}-${index}`}
                    className="flex items-center justify-between px-3 py-2 bg-muted rounded-md text-sm"
                  >
                    <div className="flex items-center gap-2 overflow-hidden">
                      <FileText className="h-4 w-4 flex-shrink-0" />
                      <span className="truncate">{file.name}</span>
                      <span className="text-muted-foreground text-xs">
                        ({(file.size / 1024).toFixed(1)} KB)
                      </span>
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => removeFile(index)}
                      className="h-6 w-6 p-0"
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Import Mode Toggle */}
          {files.length > 1 && (
            <div className="flex gap-2">
              <Button
                variant={!mergeMode ? "default" : "outline"}
                size="sm"
                onClick={() => setMergeMode(false)}
                className="flex-1"
              >
                <Files className="h-4 w-4 mr-1" />
                Separate Tables
              </Button>
              <Button
                variant={mergeMode ? "default" : "outline"}
                size="sm"
                onClick={() => setMergeMode(true)}
                className="flex-1"
              >
                <Layers className="h-4 w-4 mr-1" />
                Merge into One
              </Button>
            </div>
          )}

          {/* Create/Append Toggle for Merge Mode */}
          {mergeMode && (
            <div className="flex gap-2">
              <Button
                variant={!appendMode ? "default" : "outline"}
                size="sm"
                onClick={() => setAppendMode(false)}
                className="flex-1"
              >
                <Plus className="h-4 w-4 mr-1" />
                Create New
              </Button>
              <Button
                variant={appendMode ? "default" : "outline"}
                size="sm"
                onClick={() => setAppendMode(true)}
                className="flex-1"
              >
                <TableIcon className="h-4 w-4 mr-1" />
                Append to Existing
              </Button>
            </div>
          )}

          {/* Target Configuration */}
          {mergeMode && appendMode ? (
            <div className="space-y-2">
              <label className="text-sm font-medium">Select Table</label>
              <TableSelector
                value={selectedTable}
                onChange={setSelectedTable}
                placeholder="Select a table to append data to..."
              />
              <p className="text-xs text-muted-foreground">
                All files will be merged and appended to this table.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              <div>
                <label className="text-sm font-medium">Catalog</label>
                <Input
                  placeholder="e.g., sales, analytics"
                  value={domain}
                  onChange={(e) =>
                    setDomain(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))
                  }
                />
              </div>
              <div>
                <label className="text-sm font-medium">Namespace</label>
                <Input
                  placeholder="e.g., imported, raw"
                  value={database}
                  onChange={(e) =>
                    setDatabase(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))
                  }
                />
              </div>
              {mergeMode && (
                <div>
                  <label className="text-sm font-medium">Table Name</label>
                  <Input
                    placeholder="e.g., combined_data, all_records"
                    value={tableName}
                  onChange={(e) =>
                    setTableName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))
                  }
                />
                <p className="text-xs text-muted-foreground mt-1">All files will be merged into this table</p>
              </div>
            )}
              <div>
                <label className="text-sm font-medium">Quality Tier</label>
                <Select value={quality} onValueChange={setQuality}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="sandbox">Sandbox (Experimentation)</SelectItem>
                    <SelectItem value="bronze">Bronze (Raw)</SelectItem>
                    <SelectItem value="silver">Silver (Cleaned)</SelectItem>
                    <SelectItem value="gold">Gold (Aggregated)</SelectItem>
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground mt-1">Applied as schema metadata</p>
              </div>

              {/* Partition Configuration - only for merge mode (create new) */}
              {mergeMode && !appendMode && validFiles.length > 0 && validFiles[0].schema && (
                <PartitionConfigPanel
                  columns={validFiles[0].schema}
                  partitionFields={partitionFields}
                  onChange={setPartitionFields}
                  disabled={loading}
                />
              )}
            </div>
          )}

          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          <Button
            onClick={handleIngest}
            disabled={
              files.length === 0 ||
              loading ||
              (mergeMode && appendMode && !selectedTable) ||
              (mergeMode && !appendMode && (!domain || !database || !tableName)) ||
              (!mergeMode && (!domain || !database))
            }
            className="w-full"
          >
            {loading ? (
              <>
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                {mergeMode ? (appendMode ? "Appending..." : "Merging...") : "Importing..."}
              </>
            ) : mergeMode ? (
              appendMode
                ? `Append ${validFiles.length} File${validFiles.length !== 1 ? "s" : ""} to Table`
                : `Merge ${validFiles.length} File${validFiles.length !== 1 ? "s" : ""} into New Table`
            ) : (
              `Import ${validFiles.length} Table${validFiles.length !== 1 ? "s" : ""}`
            )}
          </Button>
        </CardContent>
      </Card>

      {/* Preview / Results Section */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle>
            {mergeResult ? "Merge Results" : results ? "Import Results" : "Preview"}
          </CardTitle>
          <CardDescription>
            {mergeResult
              ? `${mergeResult.files_merged} files merged into ${mergeResult.table}`
              : results
              ? `${results.imported.length} succeeded, ${results.errors.length} failed`
              : previews.length > 0
              ? mergeMode
                ? `${validFiles.length} files, ${totalRows.toLocaleString()} total rows to merge`
                : `${validFiles.length} tables, ${totalRows.toLocaleString()} total rows`
              : "Select files to preview"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {previewLoading ? (
            <div className="flex items-center justify-center py-12 text-muted-foreground">
              <Loader2 className="h-6 w-6 mr-2 animate-spin" />
              Analyzing files...
            </div>
          ) : mergeResult ? (
            <div className="space-y-4">
              {/* Merge Success */}
              <div className="space-y-2">
                <div className="text-sm font-medium text-green-600 flex items-center gap-1">
                  <CheckCircle className="h-4 w-4" />
                  Merged Successfully
                </div>
                <div className="px-3 py-3 bg-green-50 dark:bg-green-950/20 border border-green-200 dark:border-green-900 rounded text-sm">
                  <div className="font-medium">{mergeResult.table}</div>
                  <div className="text-xs text-muted-foreground mt-1">
                    {mergeResult.total_rows.toLocaleString()} total rows, {mergeResult.total_columns} columns
                  </div>
                  <div className="mt-2 space-y-1">
                    <div className="text-xs font-medium text-muted-foreground">Files merged:</div>
                    {mergeResult.file_details.map((detail, idx) => (
                      <div key={idx} className="text-xs text-muted-foreground flex justify-between">
                        <span>{detail.file}</span>
                        <span>{detail.rows.toLocaleString()} rows</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Merge Errors */}
              {mergeResult.errors.length > 0 && (
                <div className="space-y-2">
                  <div className="text-sm font-medium text-red-600 flex items-center gap-1">
                    <AlertCircle className="h-4 w-4" />
                    Some files failed
                  </div>
                  <div className="space-y-1 max-h-32 overflow-y-auto">
                    {mergeResult.errors.map((item, idx) => (
                      <div
                        key={idx}
                        className="px-3 py-2 bg-red-50 dark:bg-red-950/20 border border-red-200 dark:border-red-900 rounded text-sm"
                      >
                        <div className="font-medium">{item.file}</div>
                        <div className="text-xs text-red-600 dark:text-red-400">
                          {item.error}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <Button
                variant="outline"
                onClick={() => {
                  setMergeResult(null);
                  setFiles([]);
                  setPreviews([]);
                  setPartitionFields([]);
                }}
                className="w-full"
              >
                Upload More Files
              </Button>
            </div>
          ) : results ? (
            <div className="space-y-4">
              {/* Success Results */}
              {results.imported.length > 0 && (
                <div className="space-y-2">
                  <div className="text-sm font-medium text-green-600 flex items-center gap-1">
                    <CheckCircle className="h-4 w-4" />
                    Imported Successfully
                  </div>
                  <div className="space-y-1 max-h-48 overflow-y-auto">
                    {results.imported.map((item, idx) => (
                      <div
                        key={idx}
                        className="px-3 py-2 bg-green-50 dark:bg-green-950/20 border border-green-200 dark:border-green-900 rounded text-sm"
                      >
                        <div className="font-medium">{item.file}</div>
                        <div className="text-xs text-muted-foreground">
                          → {item.table} ({item.rows?.toLocaleString()} rows,{" "}
                          {item.columns} columns)
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Error Results */}
              {results.errors.length > 0 && (
                <div className="space-y-2">
                  <div className="text-sm font-medium text-red-600 flex items-center gap-1">
                    <AlertCircle className="h-4 w-4" />
                    Failed
                  </div>
                  <div className="space-y-1 max-h-48 overflow-y-auto">
                    {results.errors.map((item, idx) => (
                      <div
                        key={idx}
                        className="px-3 py-2 bg-red-50 dark:bg-red-950/20 border border-red-200 dark:border-red-900 rounded text-sm"
                      >
                        <div className="font-medium">{item.file}</div>
                        <div className="text-xs text-red-600 dark:text-red-400">
                          {item.error}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <Button
                variant="outline"
                onClick={() => {
                  setResults(null);
                  setFiles([]);
                  setPreviews([]);
                  setPartitionFields([]);
                }}
                className="w-full"
              >
                Upload More Files
              </Button>
            </div>
          ) : previews.length > 0 ? (
            <div className="space-y-2 max-h-96 overflow-y-auto">
              {previews.map((preview, idx) => (
                <div
                  key={idx}
                  className={`px-3 py-2 border rounded text-sm ${
                    preview.error
                      ? "bg-red-50 dark:bg-red-950/20 border-red-200 dark:border-red-900"
                      : "bg-muted border-muted-foreground/20"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <div className="font-medium flex items-center gap-2">
                      {preview.error ? (
                        <AlertCircle className="h-4 w-4 text-red-500" />
                      ) : (
                        <FileText className="h-4 w-4" />
                      )}
                      {preview.file}
                    </div>
                    {!preview.error && (
                      <Badge variant="outline" className="text-xs">
                        {preview.rows?.toLocaleString()} rows
                      </Badge>
                    )}
                  </div>
                  {preview.error ? (
                    <div className="text-xs text-red-600 dark:text-red-400 mt-1">
                      {preview.error}
                    </div>
                  ) : (
                    <div className="mt-1 space-y-1">
                      <div className="text-xs text-muted-foreground">
                        Table: <span className="font-mono">{preview.table_name}</span>
                      </div>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {preview.schema?.slice(0, 5).map((col) => (
                          <Badge key={col.name} variant="secondary" className="text-xs">
                            {col.name}
                          </Badge>
                        ))}
                        {preview.schema && preview.schema.length > 5 && (
                          <Badge variant="secondary" className="text-xs">
                            +{preview.schema.length - 5} more
                          </Badge>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              No files selected. Select multiple files to preview them.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
