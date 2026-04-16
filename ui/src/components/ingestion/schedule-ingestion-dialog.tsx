"use client";

import { useState, useEffect, useCallback } from "react";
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
import { Switch } from "@/components/ui/switch";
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
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Clock,
  Globe,
  FileIcon,
  FolderSearch,
  AppWindow,
  AlertCircle,
  Loader2,
  ChevronDown,
  Play,
} from "lucide-react";
import {
  scheduleFromConfig,
  previewServerSource,
  type ServerSourceConfig,
} from "@/lib/api";
import { getCronNextRuns, describeCron } from "@/lib/scheduler-api";
import {
  INGESTION_CRON_PRESETS,
  COMMON_TIMEZONES,
  type IngestionSourceType,
  type QuickScheduleRequest,
} from "@/types/ingestion";

interface ScheduleIngestionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSuccess?: () => void;
  // Optional pre-filled values from server source config
  initialConfig?: Partial<{
    source_type: IngestionSourceType;
    source_path?: string;
    source_url?: string;
    headers?: Record<string, string>;
    json_path?: string;
    file_pattern?: string;
    recursive?: boolean;
    timeout?: number;
    normalize_columns?: boolean;
    // Target
    target_table?: string;
    write_mode?: "append" | "overwrite";
    create_table?: boolean;
  }>;
}

export function ScheduleIngestionDialog({
  open,
  onOpenChange,
  onSuccess,
  initialConfig,
}: ScheduleIngestionDialogProps) {
  // Job identification
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  // Schedule
  const [cronExpression, setCronExpression] = useState("0 * * * *");
  const [timezone, setTimezone] = useState("UTC");
  const [cronDescription, setCronDescription] = useState<string | null>(null);
  const [nextRuns, setNextRuns] = useState<string[]>([]);

  // Source configuration
  const [sourceType, setSourceType] = useState<IngestionSourceType>("api");
  const [sourcePath, setSourcePath] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [headers, setHeaders] = useState("");
  const [jsonPath, setJsonPath] = useState("");
  const [filePattern, setFilePattern] = useState("*.csv");
  const [recursive, setRecursive] = useState(false);
  const [requestTimeout, setRequestTimeout] = useState(30);
  const [normalizeColumns, setNormalizeColumns] = useState(true);

  // Application source fields
  const [appName, setAppName] = useState("home_assistant");
  const [appUrl, setAppUrl] = useState("");
  const [appToken, setAppToken] = useState("");
  const [appEndpoint, setAppEndpoint] = useState<"states" | "history">("states");
  const [entityFilter, setEntityFilter] = useState("");

  // Target configuration
  const [targetTable, setTargetTable] = useState("");
  const [writeMode, setWriteMode] = useState<"append" | "overwrite">("append");
  const [createTable, setCreateTable] = useState(false);

  // Tags
  const [tags, setTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState("");

  // Advanced options
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [maxRuntime, setMaxRuntime] = useState(3600);
  const [retryCount, setRetryCount] = useState(0);

  // UI state
  const [loading, setLoading] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{
    success: boolean;
    rowCount?: number;
    columns?: string[];
  } | null>(null);

  // Initialize from initial config
  useEffect(() => {
    if (open && initialConfig) {
      if (initialConfig.source_type) setSourceType(initialConfig.source_type);
      if (initialConfig.source_path) setSourcePath(initialConfig.source_path);
      if (initialConfig.source_url) setSourceUrl(initialConfig.source_url);
      if (initialConfig.headers) {
        const headerLines = Object.entries(initialConfig.headers)
          .map(([k, v]) => `${k}: ${v}`)
          .join("\n");
        setHeaders(headerLines);
      }
      if (initialConfig.json_path) setJsonPath(initialConfig.json_path);
      if (initialConfig.file_pattern) setFilePattern(initialConfig.file_pattern);
      if (initialConfig.recursive !== undefined) setRecursive(initialConfig.recursive);
      if (initialConfig.timeout) setRequestTimeout(initialConfig.timeout);
      if (initialConfig.normalize_columns !== undefined) {
        setNormalizeColumns(initialConfig.normalize_columns);
      }
      if (initialConfig.target_table) setTargetTable(initialConfig.target_table);
      if (initialConfig.write_mode) setWriteMode(initialConfig.write_mode);
      if (initialConfig.create_table !== undefined) setCreateTable(initialConfig.create_table);

      // Auto-generate name from target table
      if (initialConfig.target_table && !name) {
        const tableParts = initialConfig.target_table.split(".");
        const tableName = tableParts[tableParts.length - 1] || "data";
        setName(`Scheduled ${tableName} ingestion`);
      }
    }
  }, [open, initialConfig, name]);

  // Update cron description when expression changes
  useEffect(() => {
    const updateCronInfo = async () => {
      if (!cronExpression) return;

      try {
        const [descResult, nextResult] = await Promise.all([
          describeCron(cronExpression),
          getCronNextRuns(cronExpression, timezone, 5),
        ]);

        if (descResult.data) {
          setCronDescription(descResult.data.description);
        }
        if (nextResult.data) {
          setNextRuns(nextResult.data.next_runs);
        }
      } catch {
        setCronDescription(null);
        setNextRuns([]);
      }
    };

    const timer = window.setTimeout(updateCronInfo, 300);
    return () => window.clearTimeout(timer);
  }, [cronExpression, timezone]);

  const parseHeaders = useCallback((): Record<string, string> | undefined => {
    if (!headers.trim()) return undefined;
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
    return Object.keys(headerObj).length > 0 ? headerObj : undefined;
  }, [headers]);

  const handleTest = async () => {
    setTesting(true);
    setError(null);
    setTestResult(null);

    const config: ServerSourceConfig = {
      source_type: sourceType,
      normalize_columns: normalizeColumns,
    };

    if (sourceType === "application") {
      config.app_name = appName;
      config.app_url = appUrl;
      config.app_token = appToken;
      config.app_endpoint = appEndpoint;
      config.entity_filter = entityFilter || undefined;
      config.timeout = requestTimeout;
    } else if (sourceType === "api") {
      config.source_url = sourceUrl;
      config.headers = parseHeaders();
      config.json_path = jsonPath || undefined;
      config.timeout = requestTimeout;
    } else {
      config.source_path = sourcePath;
      if (sourceType === "directory") {
        config.file_pattern = filePattern;
        config.recursive = recursive;
      }
    }

    const result = await previewServerSource(config, 10);
    setTesting(false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setTestResult({
        success: true,
        rowCount: result.data.total_rows,
        columns: result.data.schema.map((s) => s.name),
      });
    }
  };

  const handleSubmit = async () => {
    setError(null);
    setLoading(true);

    const request: QuickScheduleRequest = {
      name,
      description: description || undefined,
      cron_expression: cronExpression,
      timezone,
      tags,
      source_type: sourceType,
      target_table: targetTable,
      write_mode: writeMode,
      create_table: createTable,
      normalize_columns: normalizeColumns,
    };

    if (sourceType === "application") {
      request.app_name = appName;
      request.app_url = appUrl;
      request.app_token = appToken;
      request.app_endpoint = appEndpoint;
      request.entity_filter = entityFilter || undefined;
    } else if (sourceType === "api") {
      request.source_url = sourceUrl;
      request.headers = parseHeaders();
      request.json_path = jsonPath || undefined;
      request.timeout = requestTimeout;
    } else {
      request.source_path = sourcePath;
      if (sourceType === "directory") {
        request.file_pattern = filePattern;
        request.recursive = recursive;
      }
    }

    const result = await scheduleFromConfig(request);
    setLoading(false);

    if (result.error) {
      setError(result.error);
    } else {
      onOpenChange(false);
      onSuccess?.();
    }
  };

  const addTag = () => {
    const tag = tagInput.trim().toLowerCase();
    if (tag && !tags.includes(tag) && tags.length < 10) {
      setTags([...tags, tag]);
      setTagInput("");
    }
  };

  const removeTag = (tag: string) => {
    setTags(tags.filter((t) => t !== tag));
  };

  // Validate target table format: catalog.namespace.table
  const isValidTargetTable = (table: string): boolean => {
    const parts = table.trim().split(".");
    return parts.length === 3 && parts.every((p) => p.length > 0 && /^[a-z][a-z0-9_]*$/.test(p));
  };

  const targetTableError = targetTable.trim() && !isValidTargetTable(targetTable)
    ? "Format: catalog.namespace.table (lowercase, alphanumeric)"
    : null;

  const canSubmit =
    name.trim() &&
    isValidTargetTable(targetTable) &&
    cronExpression.trim() &&
    ((sourceType === "api" && sourceUrl.trim()) ||
      (sourceType === "application" && appUrl.trim() && appToken.trim()) ||
      (sourceType !== "api" && sourceType !== "application" && sourcePath.trim()));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Clock className="h-5 w-5" />
            Schedule Ingestion
          </DialogTitle>
          <DialogDescription>
            Create a scheduled job to automatically ingest data on a recurring basis.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Job Name & Description */}
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="name">Job Name</Label>
              <Input
                id="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g., Daily Customer API Sync"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="description">Description (optional)</Label>
              <Input
                id="description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="e.g., Syncs customer data from CRM API"
              />
            </div>
          </div>

          {/* Source Configuration */}
          <div className="space-y-4 border-t pt-4">
            <h4 className="font-medium">Source</h4>

            <div className="grid grid-cols-4 gap-2">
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
                variant={sourceType === "application" ? "default" : "outline"}
                size="sm"
                onClick={() => setSourceType("application")}
                className="flex items-center gap-1"
              >
                <AppWindow className="h-4 w-4" />
                Application
              </Button>
            </div>

            {sourceType === "api" && (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-4">
                  <div className="space-y-2">
                    <Label htmlFor="source-url">API URL</Label>
                    <Input
                      id="source-url"
                      value={sourceUrl}
                      onChange={(e) => setSourceUrl(e.target.value)}
                      placeholder="https://api.example.com/data"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="json-path">JSON Path (optional)</Label>
                    <Input
                      id="json-path"
                      value={jsonPath}
                      onChange={(e) => setJsonPath(e.target.value)}
                      placeholder="data.items"
                    />
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="headers">HTTP Headers (optional)</Label>
                  <Textarea
                    id="headers"
                    value={headers}
                    onChange={(e) => setHeaders(e.target.value)}
                    placeholder="Authorization: Bearer token123&#10;X-API-Key: your-key"
                    rows={2}
                    className="font-mono text-sm"
                  />
                </div>
              </div>
            )}

            {(sourceType === "file" || sourceType === "directory") && (
              <div className="space-y-3">
                {sourceType === "file" ? (
                  <div className="space-y-2">
                    <Label htmlFor="source-path">File Path</Label>
                    <Input
                      id="source-path"
                      value={sourcePath}
                      onChange={(e) => setSourcePath(e.target.value)}
                      placeholder="/data/reports/daily.csv"
                    />
                  </div>
                ) : (
                  <>
                    <div className="grid grid-cols-2 gap-4">
                      <div className="space-y-2">
                        <Label htmlFor="source-path">Directory Path</Label>
                        <Input
                          id="source-path"
                          value={sourcePath}
                          onChange={(e) => setSourcePath(e.target.value)}
                          placeholder="/data/reports"
                        />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="file-pattern">File Pattern</Label>
                        <Input
                          id="file-pattern"
                          value={filePattern}
                          onChange={(e) => setFilePattern(e.target.value)}
                          placeholder="*.csv"
                        />
                      </div>
                    </div>
                    <div className="flex items-center justify-between">
                      <Label htmlFor="recursive">Scan Subdirectories</Label>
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

            {sourceType === "application" && (
              <div className="space-y-3">
                <div className="space-y-2">
                  <Label htmlFor="app-name">Application</Label>
                  <Select value={appName} onValueChange={setAppName}>
                    <SelectTrigger id="app-name">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="home_assistant">Home Assistant</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="grid grid-cols-2 gap-4">
                  <div className="space-y-2">
                    <Label htmlFor="app-url">Home Assistant URL</Label>
                    <Input
                      id="app-url"
                      value={appUrl}
                      onChange={(e) => setAppUrl(e.target.value)}
                      placeholder="http://192.168.1.x:8123"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="app-endpoint">Endpoint</Label>
                    <Select value={appEndpoint} onValueChange={(v) => setAppEndpoint(v as "states" | "history")}>
                      <SelectTrigger id="app-endpoint">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="states">States (current entity states)</SelectItem>
                        <SelectItem value="history">History (state changes over time)</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="app-token">Long-Lived Access Token</Label>
                  <Input
                    id="app-token"
                    type="password"
                    value={appToken}
                    onChange={(e) => setAppToken(e.target.value)}
                    placeholder="Paste your Home Assistant token"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="entity-filter">Entity Filter (optional)</Label>
                  <Input
                    id="entity-filter"
                    value={entityFilter}
                    onChange={(e) => setEntityFilter(e.target.value)}
                    placeholder="sensor., light., climate."
                  />
                  <p className="text-xs text-muted-foreground">
                    Comma-separated entity ID prefixes to include. Leave empty for all entities.
                  </p>
                </div>
              </div>
            )}

            <Button
              variant="outline"
              size="sm"
              onClick={handleTest}
              disabled={
                testing ||
                (sourceType === "api" && !sourceUrl.trim()) ||
                (sourceType === "application" && (!appUrl.trim() || !appToken.trim())) ||
                (sourceType !== "api" && sourceType !== "application" && !sourcePath.trim())
              }
            >
              {testing ? (
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
              ) : (
                <Play className="h-4 w-4 mr-2" />
              )}
              Test Source
            </Button>

            {testResult && (
              <Alert className="bg-green-500/10 border-green-500/30">
                <AlertDescription>
                  Source validated: {testResult.rowCount?.toLocaleString()} rows,{" "}
                  {testResult.columns?.length} columns
                </AlertDescription>
              </Alert>
            )}
          </div>

          {/* Target Configuration */}
          <div className="space-y-4 border-t pt-4">
            <h4 className="font-medium">Target</h4>
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="target-table">Target Table</Label>
                <Input
                  id="target-table"
                  value={targetTable}
                  onChange={(e) => setTargetTable(e.target.value.toLowerCase())}
                  placeholder="catalog.namespace.table"
                  className={targetTableError ? "border-destructive" : ""}
                />
                {targetTableError ? (
                  <p className="text-xs text-destructive">{targetTableError}</p>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    Format: catalog.namespace.table
                  </p>
                )}
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label>Write Mode</Label>
                  <Select value={writeMode} onValueChange={(v) => setWriteMode(v as "append" | "overwrite")}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="append">Append</SelectItem>
                      <SelectItem value="overwrite">Overwrite</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="flex items-center justify-between pt-6">
                  <Label htmlFor="create-table">Create if Missing</Label>
                  <Switch
                    id="create-table"
                    checked={createTable}
                    onCheckedChange={setCreateTable}
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Schedule Configuration */}
          <div className="space-y-4 border-t pt-4">
            <h4 className="font-medium">Schedule</h4>

            <div className="flex flex-wrap gap-2">
              {INGESTION_CRON_PRESETS.slice(0, 6).map((preset) => (
                <Button
                  key={preset.expression}
                  type="button"
                  variant={cronExpression === preset.expression ? "default" : "outline"}
                  size="sm"
                  onClick={() => setCronExpression(preset.expression)}
                >
                  {preset.label}
                </Button>
              ))}
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="cron">Cron Expression</Label>
                <Input
                  id="cron"
                  value={cronExpression}
                  onChange={(e) => setCronExpression(e.target.value)}
                  placeholder="0 * * * *"
                  className="font-mono"
                />
                {cronDescription && (
                  <p className="text-xs text-muted-foreground">{cronDescription}</p>
                )}
              </div>
              <div className="space-y-2">
                <Label htmlFor="timezone">Timezone</Label>
                <Select value={timezone} onValueChange={setTimezone}>
                  <SelectTrigger id="timezone">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {COMMON_TIMEZONES.map((tz) => (
                      <SelectItem key={tz} value={tz}>
                        {tz}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            {nextRuns.length > 0 && (
              <div className="text-xs text-muted-foreground">
                <span className="font-medium">Next runs: </span>
                {nextRuns.slice(0, 3).map((run, i) => (
                  <span key={i}>
                    {new Date(run).toLocaleString()}
                    {i < 2 && ", "}
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Tags */}
          <div className="space-y-2 border-t pt-4">
            <Label>Tags (optional)</Label>
            <div className="flex gap-2">
              <Input
                value={tagInput}
                onChange={(e) => setTagInput(e.target.value)}
                placeholder="Add a tag..."
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag();
                  }
                }}
              />
              <Button type="button" variant="outline" onClick={addTag}>
                Add
              </Button>
            </div>
            {tags.length > 0 && (
              <div className="flex flex-wrap gap-1 mt-2">
                {tags.map((tag) => (
                  <Badge
                    key={tag}
                    variant="secondary"
                    className="cursor-pointer"
                    onClick={() => removeTag(tag)}
                  >
                    {tag} &times;
                  </Badge>
                ))}
              </div>
            )}
          </div>

          {/* Advanced Options */}
          <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen}>
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="w-full justify-between">
                Advanced Options
                <ChevronDown
                  className={`h-4 w-4 transition-transform ${advancedOpen ? "rotate-180" : ""}`}
                />
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-4 pt-4">
              <div className="flex items-center justify-between">
                <Label htmlFor="normalize">Normalize Column Names</Label>
                <Switch
                  id="normalize"
                  checked={normalizeColumns}
                  onCheckedChange={setNormalizeColumns}
                />
              </div>
              <div className={`grid gap-4 ${sourceType === "api" ? "grid-cols-3" : "grid-cols-2"}`}>
                {sourceType === "api" && (
                  <div className="space-y-2">
                    <Label htmlFor="request-timeout">Request Timeout (sec)</Label>
                    <Input
                      id="request-timeout"
                      type="number"
                      min={5}
                      max={300}
                      value={requestTimeout}
                      onChange={(e) => setRequestTimeout(parseInt(e.target.value) || 30)}
                    />
                  </div>
                )}
                <div className="space-y-2">
                  <Label htmlFor="max-runtime">Max Runtime (sec)</Label>
                  <Input
                    id="max-runtime"
                    type="number"
                    min={60}
                    max={86400}
                    value={maxRuntime}
                    onChange={(e) => setMaxRuntime(parseInt(e.target.value) || 3600)}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="retry-count">Retry Count</Label>
                  <Input
                    id="retry-count"
                    type="number"
                    min={0}
                    max={10}
                    value={retryCount}
                    onChange={(e) => setRetryCount(parseInt(e.target.value) || 0)}
                  />
                </div>
              </div>
            </CollapsibleContent>
          </Collapsible>

          {/* Error Display */}
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!canSubmit || loading}>
            {loading && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            Create Schedule
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
