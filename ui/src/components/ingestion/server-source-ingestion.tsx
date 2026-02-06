"use client";

import { useState, useCallback, useEffect } from "react";
import {
  Server,
  FolderSearch,
  Globe,
  AlertCircle,
  CheckCircle,
  FileIcon,
  Plus,
  TableIcon,
  Loader2,
  RefreshCw,
  Clock,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { logWorkload } from "@/lib/api";
import { TableSelector } from "./table-selector";
import { ScheduleIngestionDialog } from "./schedule-ingestion-dialog";
import {
  getServerAllowedPaths,
  previewServerSource,
  ingestFromServerSource,
  type ServerSourceType,
  type ServerSourceConfig,
  type ServerSourcePreviewResult,
} from "@/lib/api";
import type { IngestionSourceType } from "@/types/ingestion";

export function ServerSourceIngestion() {
  // Source type
  const [sourceType, setSourceType] = useState<ServerSourceType>("file");

  // File/directory config
  const [sourcePath, setSourcePath] = useState("");
  const [filePattern, setFilePattern] = useState("*.csv");
  const [recursive, setRecursive] = useState(false);

  // API config
  const [sourceUrl, setSourceUrl] = useState("");
  const [headers, setHeaders] = useState("");
  const [jsonPath, setJsonPath] = useState("");
  const [timeout, setTimeout] = useState(30);

  // Options
  const [normalizeColumns, setNormalizeColumns] = useState(true);

  // Target config
  const [mode, setMode] = useState<"create" | "append">("create");
  const [domain, setDomain] = useState("");
  const [database, setDatabase] = useState("");
  const [tableName, setTableName] = useState("");
  const [tier, setTier] = useState<"bronze" | "silver" | "gold" | "sandbox">("bronze");
  const [selectedTable, setSelectedTable] = useState("");
  const [writeMode, setWriteMode] = useState<"append" | "overwrite">("append");

  // Preview state
  const [preview, setPreview] = useState<ServerSourcePreviewResult | null>(null);
  const [allowedPaths, setAllowedPaths] = useState<string[]>([]);

  // UI state
  const [loading, setLoading] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [scheduleDialogOpen, setScheduleDialogOpen] = useState(false);

  // Load allowed paths on mount
  useEffect(() => {
    getServerAllowedPaths().then((result) => {
      if (result.data) {
        setAllowedPaths(result.data.allowed_paths);
      }
    });
  }, []);

  const buildConfig = useCallback((): ServerSourceConfig => {
    const config: ServerSourceConfig = {
      source_type: sourceType,
      normalize_columns: normalizeColumns,
    };

    if (sourceType === "file" || sourceType === "directory") {
      config.source_path = sourcePath;
      if (sourceType === "directory") {
        config.file_pattern = filePattern;
        config.recursive = recursive;
      }
    } else if (sourceType === "api") {
      config.source_url = sourceUrl;
      config.timeout = timeout;
      if (headers.trim()) {
        // Parse Key: Value format
        const headerObj: Record<string, string> = {};
        headers.split("\n").forEach((line) => {
          const colonIdx = line.indexOf(":");
          if (colonIdx > 0) {
            const key = line.slice(0, colonIdx).trim();
            const value = line.slice(colonIdx + 1).trim();
            if (key && value) {
              headerObj[key] = value;
            }
          }
        });
        if (Object.keys(headerObj).length > 0) {
          config.headers = headerObj;
        }
      }
      if (jsonPath.trim()) {
        config.json_path = jsonPath;
      }
    }

    return config;
  }, [
    sourceType,
    sourcePath,
    filePattern,
    recursive,
    sourceUrl,
    headers,
    jsonPath,
    timeout,
    normalizeColumns,
  ]);

  const handlePreview = async () => {
    setError(null);
    setSuccess(null);
    setPreview(null);
    setPreviewing(true);

    const config = buildConfig();
    const result = await previewServerSource(config, 100);

    setPreviewing(false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setPreview(result.data);
      // Auto-generate table name from path or URL
      if (sourceType === "file" && sourcePath) {
        const fileName = sourcePath.split("/").pop()?.replace(/\.[^.]+$/, "") || "";
        setTableName(fileName.toLowerCase().replace(/[^a-z0-9]/g, "_"));
      } else if (sourceType === "directory" && sourcePath) {
        const dirName = sourcePath.split("/").filter(Boolean).pop() || "";
        setTableName(dirName.toLowerCase().replace(/[^a-z0-9]/g, "_"));
      }
    }
  };

  const handleIngest = async () => {
    setError(null);
    setSuccess(null);

    if (mode === "create" && (!domain || !database || !tableName)) {
      setError("Please fill in all target fields");
      return;
    }

    if (mode === "append" && !selectedTable) {
      setError("Please select a table to append to");
      return;
    }

    setLoading(true);

    let namespace: string;
    let targetTable: string;
    let createTable = false;

    if (mode === "append") {
      const parts = selectedTable.split(".");
      if (parts.length !== 3) {
        setError("Invalid table identifier");
        setLoading(false);
        return;
      }
      namespace = `${parts[0]}.${parts[1]}`;
      targetTable = parts[2];
    } else {
      namespace = `${domain}.${database}`;
      targetTable = tableName;
      createTable = true;
    }

    const config = buildConfig();
    const result = await ingestFromServerSource(
      namespace,
      targetTable,
      config,
      writeMode,
      createTable,
      tier
    );

    setLoading(false);

    if (result.error) {
      setError(result.error);
      logWorkload("ingestion", "server_source_failed", {
        source_type: sourceType,
        error: result.error,
      });
    } else if (result.data) {
      const action = mode === "append" ? "appended to" : "ingested into";
      setSuccess(
        `Successfully ${action} ${result.data.rows_ingested} rows to ${result.data.table}`
      );
      logWorkload("ingestion", "server_source_ingested", {
        source_type: sourceType,
        table: result.data.table,
        rows: result.data.rows_ingested,
      });
      setPreview(null);
    }
  };

  const canPreview =
    (sourceType === "file" && sourcePath.trim()) ||
    (sourceType === "directory" && sourcePath.trim()) ||
    (sourceType === "api" && sourceUrl.trim());

  const canIngest =
    preview &&
    ((mode === "create" && domain && database && tableName) ||
      (mode === "append" && selectedTable));

  return (
    <div className="flex gap-6 h-full">
      {/* Config Section */}
      <Card className="w-[400px] flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Server className="h-5 w-5" />
            Server Source
          </CardTitle>
          <CardDescription>
            Ingest data from server paths, directories, or APIs
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 flex-1 overflow-auto">
          {/* Source Type Selector */}
          <div className="space-y-2">
            <Label>Source Type</Label>
            <div className="grid grid-cols-3 gap-2">
              <Button
                type="button"
                variant={sourceType === "file" ? "default" : "outline"}
                size="sm"
                onClick={() => setSourceType("file")}
                className="flex items-center gap-1"
              >
                <FileIcon className="h-4 w-4" />
                File
              </Button>
              <Button
                type="button"
                variant={sourceType === "directory" ? "default" : "outline"}
                size="sm"
                onClick={() => setSourceType("directory")}
                className="flex items-center gap-1"
              >
                <FolderSearch className="h-4 w-4" />
                Directory
              </Button>
              <Button
                type="button"
                variant={sourceType === "api" ? "default" : "outline"}
                size="sm"
                onClick={() => setSourceType("api")}
                className="flex items-center gap-1"
              >
                <Globe className="h-4 w-4" />
                API
              </Button>
            </div>
          </div>

          {/* File/Directory Config */}
          {(sourceType === "file" || sourceType === "directory") && (
            <div className="space-y-3">
              <div className="space-y-2">
                <Label htmlFor="source-path">
                  {sourceType === "file" ? "File Path" : "Directory Path"}
                </Label>
                <Input
                  id="source-path"
                  placeholder={
                    sourceType === "file"
                      ? "/data/sales/2024/report.csv"
                      : "/data/sales/2024"
                  }
                  value={sourcePath}
                  onChange={(e) => setSourcePath(e.target.value)}
                />
                {allowedPaths.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    Allowed paths: {allowedPaths.join(", ")}
                  </p>
                )}
              </div>

              {sourceType === "directory" && (
                <>
                  <div className="space-y-2">
                    <Label htmlFor="file-pattern">File Pattern</Label>
                    <Input
                      id="file-pattern"
                      placeholder="*.csv"
                      value={filePattern}
                      onChange={(e) => setFilePattern(e.target.value)}
                    />
                    <p className="text-xs text-muted-foreground">
                      Glob pattern to match files (e.g., *.csv, data_*.json)
                    </p>
                  </div>
                  <div className="flex items-center justify-between">
                    <div>
                      <Label htmlFor="recursive">Scan Subdirectories</Label>
                      <p className="text-xs text-muted-foreground">
                        Include files in nested folders
                      </p>
                    </div>
                    <Switch
                      id="recursive"
                      checked={recursive}
                      onCheckedChange={setRecursive}
                    />
                  </div>
                </>
              )}
            </div>
          )}

          {/* API Config */}
          {sourceType === "api" && (
            <div className="space-y-3">
              <div className="space-y-2">
                <Label htmlFor="source-url">API URL</Label>
                <Input
                  id="source-url"
                  placeholder="https://api.example.com/data"
                  value={sourceUrl}
                  onChange={(e) => setSourceUrl(e.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="headers">HTTP Headers (optional)</Label>
                <Textarea
                  id="headers"
                  placeholder="Authorization: Bearer token123&#10;X-API-Key: your-key"
                  value={headers}
                  onChange={(e) => setHeaders(e.target.value)}
                  rows={3}
                  className="font-mono text-sm"
                />
                <p className="text-xs text-muted-foreground">
                  One header per line in Key: Value format
                </p>
              </div>
              <div className="space-y-2">
                <Label htmlFor="json-path">JSON Path (optional)</Label>
                <Input
                  id="json-path"
                  placeholder="data.items"
                  value={jsonPath}
                  onChange={(e) => setJsonPath(e.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  Dot notation path to extract data array (e.g., data.results)
                </p>
              </div>
              <div className="space-y-2">
                <Label htmlFor="timeout">Timeout (seconds)</Label>
                <Input
                  id="timeout"
                  type="number"
                  min={5}
                  max={300}
                  value={timeout}
                  onChange={(e) => setTimeout(parseInt(e.target.value) || 30)}
                />
              </div>
            </div>
          )}

          {/* Options */}
          <div className="pt-2 border-t space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <Label htmlFor="normalize">Normalize Columns</Label>
                <p className="text-xs text-muted-foreground">
                  Convert to snake_case
                </p>
              </div>
              <Switch
                id="normalize"
                checked={normalizeColumns}
                onCheckedChange={setNormalizeColumns}
              />
            </div>
          </div>

          {/* Preview Button */}
          <Button
            onClick={handlePreview}
            disabled={!canPreview || previewing}
            className="w-full"
            variant="outline"
          >
            {previewing ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : (
              <RefreshCw className="h-4 w-4 mr-2" />
            )}
            Preview Data
          </Button>

          {/* Target Configuration */}
          {preview && (
            <div className="pt-4 border-t space-y-4">
              <h4 className="font-medium">Target Table</h4>

              {/* Mode Toggle */}
              <div className="flex gap-2">
                <Button
                  variant={mode === "create" ? "default" : "outline"}
                  size="sm"
                  onClick={() => setMode("create")}
                  className="flex-1"
                >
                  <Plus className="h-4 w-4 mr-1" />
                  Create New
                </Button>
                <Button
                  variant={mode === "append" ? "default" : "outline"}
                  size="sm"
                  onClick={() => setMode("append")}
                  className="flex-1"
                >
                  <TableIcon className="h-4 w-4 mr-1" />
                  Append
                </Button>
              </div>

              {mode === "create" ? (
                <div className="space-y-3">
                  <div>
                    <Label htmlFor="domain">Catalog</Label>
                    <Input
                      id="domain"
                      placeholder="e.g., sales, analytics"
                      value={domain}
                      onChange={(e) =>
                        setDomain(
                          e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "")
                        )
                      }
                    />
                  </div>
                  <div>
                    <Label htmlFor="database">Namespace</Label>
                    <Input
                      id="database"
                      placeholder="e.g., raw, cleaned, aggregated"
                      value={database}
                      onChange={(e) =>
                        setDatabase(
                          e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "")
                        )
                      }
                    />
                  </div>
                  <div>
                    <Label htmlFor="tier">Tier</Label>
                    <Select value={tier} onValueChange={(v) => setTier(v as typeof tier)}>
                      <SelectTrigger id="tier">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="bronze">Bronze (Raw)</SelectItem>
                        <SelectItem value="silver">Silver (Cleaned)</SelectItem>
                        <SelectItem value="gold">Gold (Aggregated)</SelectItem>
                        <SelectItem value="sandbox">Sandbox (Experimental)</SelectItem>
                      </SelectContent>
                    </Select>
                    <p className="text-xs text-muted-foreground mt-1">
                      Determines S3 bucket for storage
                    </p>
                  </div>
                  <div>
                    <Label htmlFor="table-name">Table</Label>
                    <Input
                      id="table-name"
                      placeholder="e.g., orders, customers"
                      value={tableName}
                      onChange={(e) =>
                        setTableName(
                          e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "")
                        )
                      }
                    />
                  </div>
                </div>
              ) : (
                <div className="space-y-2">
                  <Label>Select Table</Label>
                  <TableSelector
                    value={selectedTable}
                    onChange={setSelectedTable}
                    placeholder="Select a table to append data to..."
                  />
                </div>
              )}

              {/* Write Mode for append */}
              {mode === "append" && (
                <div className="space-y-2">
                  <Label>Write Mode</Label>
                  <Select
                    value={writeMode}
                    onValueChange={(v) => setWriteMode(v as "append" | "overwrite")}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="append">Append (add rows)</SelectItem>
                      <SelectItem value="overwrite">
                        Overwrite (replace all)
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              )}
            </div>
          )}

          {/* Messages */}
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {success && (
            <Alert>
              <CheckCircle className="h-4 w-4 text-green-500" />
              <AlertDescription>{success}</AlertDescription>
            </Alert>
          )}

          {/* Ingest & Schedule Buttons */}
          {preview && (
            <div className="flex gap-2">
              <Button
                onClick={handleIngest}
                disabled={!canIngest || loading}
                className="flex-1"
              >
                {loading ? (
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                ) : null}
                {mode === "append" ? "Append Data" : "Create Table & Ingest"}
              </Button>
              <Button
                variant="outline"
                onClick={() => setScheduleDialogOpen(true)}
                disabled={!canIngest}
                title="Schedule this ingestion to run automatically"
              >
                <Clock className="h-4 w-4 mr-2" />
                Schedule
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Preview Section */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle>Preview</CardTitle>
          <CardDescription>
            {preview ? (
              <span className="flex items-center gap-2">
                {preview.total_rows.toLocaleString()} rows,{" "}
                {preview.schema.length} columns
                {preview.files_found && (
                  <Badge variant="secondary">
                    {preview.files_found.length} files
                  </Badge>
                )}
              </span>
            ) : (
              "Configure a source and click Preview to see data"
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {previewing ? (
            <div className="text-center py-12 text-muted-foreground">
              <Loader2 className="h-8 w-8 mx-auto animate-spin mb-4" />
              Loading preview...
            </div>
          ) : preview ? (
            <div className="space-y-4">
              {/* Files found (for directory) */}
              {preview.files_found && preview.files_found.length > 0 && (
                <div className="p-3 bg-muted rounded-md">
                  <p className="text-sm font-medium mb-2">
                    Files found ({preview.files_found.length}):
                  </p>
                  <div className="text-xs text-muted-foreground max-h-24 overflow-y-auto">
                    {preview.files_found.map((file, i) => (
                      <div key={i} className="truncate">
                        {file}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Data table */}
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b">
                      {preview.schema.map((col) => (
                        <th
                          key={col.name}
                          className="px-3 py-2 text-left font-medium"
                        >
                          <div>{col.name}</div>
                          <Badge variant="outline" className="text-xs mt-1">
                            {col.type}
                          </Badge>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.schema[0] &&
                      preview.data[preview.schema[0].name]
                        ?.slice(0, 10)
                        .map((_, rowIdx) => (
                          <tr key={rowIdx} className="border-b">
                            {preview.schema.map((col) => (
                              <td
                                key={col.name}
                                className="px-3 py-2 font-mono text-xs"
                              >
                                {String(
                                  preview.data[col.name]?.[rowIdx] ?? ""
                                )}
                              </td>
                            ))}
                          </tr>
                        ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              <Server className="h-12 w-12 mx-auto mb-4 opacity-50" />
              <p>No data to preview</p>
              <p className="text-sm mt-2">
                Configure a source and click "Preview Data" to see contents
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Schedule Dialog */}
      <ScheduleIngestionDialog
        open={scheduleDialogOpen}
        onOpenChange={setScheduleDialogOpen}
        onSuccess={() => {
          setSuccess("Scheduled ingestion created successfully");
        }}
        initialConfig={{
          source_type: sourceType as IngestionSourceType,
          source_path: sourcePath || undefined,
          source_url: sourceUrl || undefined,
          headers: headers.trim()
            ? Object.fromEntries(
                headers.split("\n").map((line) => {
                  const colonIdx = line.indexOf(":");
                  return colonIdx > 0
                    ? [line.slice(0, colonIdx).trim(), line.slice(colonIdx + 1).trim()]
                    : ["", ""];
                }).filter(([k]) => k)
              )
            : undefined,
          json_path: jsonPath || undefined,
          file_pattern: filePattern || undefined,
          recursive,
          timeout,
          normalize_columns: normalizeColumns,
          target_table:
            mode === "create" && domain && database && tableName
              ? `${domain}.${database}.${tableName}`
              : mode === "append" && selectedTable
              ? selectedTable
              : undefined,
          write_mode: writeMode,
          create_table: mode === "create",
        }}
      />
    </div>
  );
}
