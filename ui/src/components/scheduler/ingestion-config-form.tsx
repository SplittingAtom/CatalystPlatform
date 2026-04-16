"use client";

import { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Play,
  Loader2,
  CheckCircle2,
  XCircle,
  FolderOpen,
  Globe,
  FileText,
  AppWindow,
  AlertCircle,
} from "lucide-react";
import type { IngestionJobConfig, IngestionTestResult } from "@/types/scheduler";
import { validateIngestionConfig, testIngestionSource } from "@/lib/scheduler-api";

interface IngestionConfigFormProps {
  config: Partial<IngestionJobConfig>;
  onChange: (config: Partial<IngestionJobConfig>) => void;
  readOnly?: boolean;
}

export function IngestionConfigForm({
  config,
  onChange,
  readOnly = false,
}: IngestionConfigFormProps) {
  const [validationError, setValidationError] = useState<string | null>(null);
  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState<IngestionTestResult | null>(null);

  const sourceType = config.source_type || "api";

  // Update a single field
  const updateConfig = useCallback(
    (field: keyof IngestionJobConfig, value: unknown) => {
      onChange({
        ...config,
        [field]: value,
      });
      // Clear test result when config changes
      setTestResult(null);
    },
    [config, onChange]
  );

  // Parse headers from text format
  const parseHeaders = (text: string): Record<string, string> => {
    const headers: Record<string, string> = {};
    text.split("\n").forEach((line) => {
      const [key, ...valueParts] = line.split(":");
      if (key && valueParts.length > 0) {
        headers[key.trim()] = valueParts.join(":").trim();
      }
    });
    return headers;
  };

  // Format headers for display
  const formatHeaders = (headers?: Record<string, string>): string => {
    if (!headers) return "";
    return Object.entries(headers)
      .map(([key, value]) => `${key}: ${value}`)
      .join("\n");
  };

  // Test the ingestion source
  const handleTest = async () => {
    setIsTesting(true);
    setTestResult(null);
    setValidationError(null);

    // Validate first
    const validationResult = await validateIngestionConfig(config);
    if (validationResult.data && !validationResult.data.valid) {
      const errors = validationResult.data.errors || [];
      setValidationError(
        errors.map((e) => `${e.loc.join(".")}: ${e.msg}`).join("; ")
      );
      setIsTesting(false);
      return;
    }

    // Test the source
    const result = await testIngestionSource(config, 10);
    if (result.data) {
      setTestResult(result.data);
    } else if (result.error) {
      setTestResult({
        success: false,
        source_type: sourceType,
        row_count: 0,
        columns: [],
        error: result.error,
      });
    }

    setIsTesting(false);
  };

  return (
    <div className="space-y-6">
      {/* Source Type Selection */}
      <div className="space-y-2">
        <Label>Source Type</Label>
        <div className="flex gap-2">
          <Button
            type="button"
            variant={sourceType === "api" ? "default" : "outline"}
            size="sm"
            onClick={() => updateConfig("source_type", "api")}
            disabled={readOnly}
            className="flex-1"
          >
            <Globe className="h-4 w-4 mr-2" />
            API
          </Button>
          <Button
            type="button"
            variant={sourceType === "file" ? "default" : "outline"}
            size="sm"
            onClick={() => updateConfig("source_type", "file")}
            disabled={readOnly}
            className="flex-1"
          >
            <FileText className="h-4 w-4 mr-2" />
            File
          </Button>
          <Button
            type="button"
            variant={sourceType === "directory" ? "default" : "outline"}
            size="sm"
            onClick={() => updateConfig("source_type", "directory")}
            disabled={readOnly}
            className="flex-1"
          >
            <FolderOpen className="h-4 w-4 mr-2" />
            Directory
          </Button>
          <Button
            type="button"
            variant={sourceType === "application" ? "default" : "outline"}
            size="sm"
            onClick={() => updateConfig("source_type", "application")}
            disabled={readOnly}
            className="flex-1"
          >
            <AppWindow className="h-4 w-4 mr-2" />
            Application
          </Button>
        </div>
      </div>

      {/* API Source Fields */}
      {sourceType === "api" && (
        <>
          <div className="space-y-2">
            <Label htmlFor="source-url">Source URL</Label>
            <Input
              id="source-url"
              value={config.source_url || ""}
              onChange={(e) => updateConfig("source_url", e.target.value)}
              placeholder="https://api.example.com/data"
              disabled={readOnly}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="headers">HTTP Headers</Label>
            <Textarea
              id="headers"
              value={formatHeaders(config.headers)}
              onChange={(e) => updateConfig("headers", parseHeaders(e.target.value))}
              placeholder="Authorization: Bearer token123&#10;Content-Type: application/json"
              rows={3}
              disabled={readOnly}
              className="font-mono text-sm"
            />
            <p className="text-xs text-muted-foreground">
              One header per line in "Key: Value" format
            </p>
          </div>

          <div className="space-y-2">
            <Label htmlFor="json-path">JSON Path (optional)</Label>
            <Input
              id="json-path"
              value={config.json_path || ""}
              onChange={(e) => updateConfig("json_path", e.target.value)}
              placeholder="data.items"
              disabled={readOnly}
            />
            <p className="text-xs text-muted-foreground">
              Dot notation path to extract data (e.g., "data.users.items")
            </p>
          </div>

          <div className="space-y-2">
            <Label htmlFor="timeout">Timeout (seconds)</Label>
            <Input
              id="timeout"
              type="number"
              value={config.timeout || 30}
              onChange={(e) => updateConfig("timeout", parseInt(e.target.value) || 30)}
              min={5}
              max={300}
              disabled={readOnly}
            />
          </div>
        </>
      )}

      {/* File Source Fields */}
      {sourceType === "file" && (
        <div className="space-y-2">
          <Label htmlFor="source-path">File Path</Label>
          <Input
            id="source-path"
            value={config.source_path || ""}
            onChange={(e) => updateConfig("source_path", e.target.value)}
            placeholder="/path/to/data.csv"
            disabled={readOnly}
          />
          <p className="text-xs text-muted-foreground">
            Supported formats: CSV, Parquet, JSON, NDJSON
          </p>
        </div>
      )}

      {/* Directory Source Fields */}
      {sourceType === "directory" && (
        <>
          <div className="space-y-2">
            <Label htmlFor="source-path">Directory Path</Label>
            <Input
              id="source-path"
              value={config.source_path || ""}
              onChange={(e) => updateConfig("source_path", e.target.value)}
              placeholder="/path/to/data/"
              disabled={readOnly}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="file-pattern">File Pattern</Label>
            <Input
              id="file-pattern"
              value={config.file_pattern || ""}
              onChange={(e) => updateConfig("file_pattern", e.target.value)}
              placeholder="*.csv"
              disabled={readOnly}
            />
            <p className="text-xs text-muted-foreground">
              Glob pattern to match files (e.g., "*.csv", "data_*.parquet")
            </p>
          </div>

          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>Recursive</Label>
              <p className="text-xs text-muted-foreground">
                Scan subdirectories for matching files
              </p>
            </div>
            <Switch
              checked={config.recursive || false}
              onCheckedChange={(checked) => updateConfig("recursive", checked)}
              disabled={readOnly}
            />
          </div>
        </>
      )}

      {/* Application Source Fields */}
      {sourceType === "application" && (
        <>
          <div className="space-y-2">
            <Label htmlFor="app-name">Application</Label>
            <Select
              value={config.app_name || "home_assistant"}
              onValueChange={(value) => updateConfig("app_name", value)}
              disabled={readOnly}
            >
              <SelectTrigger id="app-name">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="home_assistant">Home Assistant</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-2">
            <Label htmlFor="app-url">Application URL</Label>
            <Input
              id="app-url"
              value={config.app_url || ""}
              onChange={(e) => updateConfig("app_url", e.target.value)}
              placeholder="http://192.168.1.x:8123"
              disabled={readOnly}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="app-endpoint">Endpoint</Label>
            <Select
              value={config.app_endpoint || "states"}
              onValueChange={(value) => updateConfig("app_endpoint", value)}
              disabled={readOnly}
            >
              <SelectTrigger id="app-endpoint">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="states">States (current entity states)</SelectItem>
                <SelectItem value="history">History (state changes over time)</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-2">
            <Label htmlFor="app-token">Access Token</Label>
            <Input
              id="app-token"
              type="password"
              value={config.app_token || ""}
              onChange={(e) => updateConfig("app_token", e.target.value)}
              placeholder="Long-lived access token"
              disabled={readOnly}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="entity-filter">Entity Filter (optional)</Label>
            <Input
              id="entity-filter"
              value={config.entity_filter || ""}
              onChange={(e) => updateConfig("entity_filter", e.target.value)}
              placeholder="sensor., light., climate."
              disabled={readOnly}
            />
            <p className="text-xs text-muted-foreground">
              Comma-separated entity ID prefixes to include. Leave empty for all entities.
            </p>
          </div>
        </>
      )}

      {/* Target Configuration */}
      <div className="pt-4 border-t space-y-4">
        <h4 className="font-medium">Target Configuration</h4>

        <div className="space-y-2">
          <Label htmlFor="target-table">Target Table</Label>
          <Input
            id="target-table"
            value={config.target_table || ""}
            onChange={(e) => updateConfig("target_table", e.target.value)}
            placeholder="catalog.namespace.table"
            disabled={readOnly}
          />
          <p className="text-xs text-muted-foreground">
            Table in "catalog.namespace.table" format
          </p>
        </div>

        <div className="space-y-2">
          <Label htmlFor="write-mode">Write Mode</Label>
          <Select
            value={config.write_mode || "append"}
            onValueChange={(value) => updateConfig("write_mode", value)}
            disabled={readOnly}
          >
            <SelectTrigger id="write-mode">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="append">Append</SelectItem>
              <SelectItem value="overwrite">Overwrite</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="flex items-center justify-between">
          <div className="space-y-0.5">
            <Label>Create Table</Label>
            <p className="text-xs text-muted-foreground">
              Create table if it doesn't exist
            </p>
          </div>
          <Switch
            checked={config.create_table || false}
            onCheckedChange={(checked) => updateConfig("create_table", checked)}
            disabled={readOnly}
          />
        </div>

        <div className="flex items-center justify-between">
          <div className="space-y-0.5">
            <Label>Normalize Columns</Label>
            <p className="text-xs text-muted-foreground">
              Convert column names to snake_case
            </p>
          </div>
          <Switch
            checked={config.normalize_columns !== false}
            onCheckedChange={(checked) => updateConfig("normalize_columns", checked)}
            disabled={readOnly}
          />
        </div>
      </div>

      {/* Test Button */}
      {!readOnly && (
        <div className="pt-4 border-t">
          <Button
            type="button"
            variant="outline"
            onClick={handleTest}
            disabled={isTesting}
            className="w-full"
          >
            {isTesting ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : (
              <Play className="h-4 w-4 mr-2" />
            )}
            Test Configuration
          </Button>
        </div>
      )}

      {/* Validation Error */}
      {validationError && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{validationError}</AlertDescription>
        </Alert>
      )}

      {/* Test Result */}
      {testResult && (
        <div className="space-y-2">
          {testResult.success ? (
            <Alert>
              <CheckCircle2 className="h-4 w-4 text-green-500" />
              <AlertDescription>
                <div className="space-y-2">
                  <p className="font-medium text-green-700">
                    Test successful - {testResult.row_count} rows found
                  </p>
                  {testResult.columns.length > 0 && (
                    <div>
                      <p className="text-xs text-muted-foreground mb-1">Columns:</p>
                      <div className="flex flex-wrap gap-1">
                        {testResult.columns.map((col) => (
                          <Badge key={col} variant="secondary" className="text-xs">
                            {col}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  )}
                  {testResult.files_found && testResult.files_found.length > 0 && (
                    <div>
                      <p className="text-xs text-muted-foreground mb-1">
                        Files found ({testResult.files_found.length}):
                      </p>
                      <ScrollArea className="h-24">
                        <ul className="text-xs space-y-1">
                          {testResult.files_found.map((file) => (
                            <li key={file} className="font-mono truncate">
                              {file}
                            </li>
                          ))}
                        </ul>
                      </ScrollArea>
                    </div>
                  )}
                </div>
              </AlertDescription>
            </Alert>
          ) : (
            <Alert variant="destructive">
              <XCircle className="h-4 w-4" />
              <AlertDescription>
                Test failed: {testResult.error || "Unknown error"}
              </AlertDescription>
            </Alert>
          )}
        </div>
      )}
    </div>
  );
}
