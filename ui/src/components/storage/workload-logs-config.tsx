"use client";

import { useEffect, useState, useCallback } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  ScrollText,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { BucketFormDialog } from "./bucket-form-dialog";
import {
  getLogsStorageConfig,
  updateLogsStorageConfig,
  createStorageBucket,
  testBucketConnectivity,
} from "@/lib/api";
import type {
  LogsStorageConfig,
  LogFormat,
  LogCompression,
  LogPartition,
  StorageBucketCreate,
  StorageBucketUpdate,
} from "@/types/storage";

const RETENTION_OPTIONS = [
  { value: "7", label: "7 days" },
  { value: "14", label: "14 days" },
  { value: "30", label: "30 days" },
  { value: "60", label: "60 days" },
  { value: "90", label: "90 days" },
  { value: "180", label: "180 days" },
  { value: "365", label: "1 year" },
];

const FORMAT_OPTIONS = [
  { value: "jsonl", label: "JSON Lines", description: "One JSON event per line" },
  { value: "json", label: "JSON", description: "Full JSON array" },
  { value: "csv", label: "CSV", description: "Comma-separated values" },
];

const COMPRESSION_OPTIONS = [
  { value: "gzip", label: "Gzip" },
  { value: "zstd", label: "Zstandard" },
  { value: "none", label: "None" },
];

const PARTITION_OPTIONS = [
  { value: "date", label: "Date", description: "logs/2026/02/05/" },
  { value: "hour", label: "Hour", description: "logs/2026/02/05/14/" },
  { value: "month", label: "Month", description: "logs/2026/02/" },
];

const SOURCE_LABELS: Record<string, { label: string; disabled?: boolean }> = {
  scheduled_jobs: { label: "Scheduled Jobs" },
  reactor_workloads: { label: "Reactor Workloads" },
  function_executions: { label: "Function Executions" },
  pipeline_runs: { label: "Pipeline Runs", disabled: true },
};

export function WorkloadLogsConfig() {
  const [config, setConfig] = useState<LogsStorageConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [formDialogOpen, setFormDialogOpen] = useState(false);

  // Local settings state
  const [retentionDays, setRetentionDays] = useState("90");
  const [logFormat, setLogFormat] = useState<LogFormat>("jsonl");
  const [compression, setCompression] = useState<LogCompression>("gzip");
  const [partitionBy, setPartitionBy] = useState<LogPartition>("date");
  const [sources, setSources] = useState<Record<string, boolean>>({
    scheduled_jobs: true,
    reactor_workloads: true,
    function_executions: true,
    pipeline_runs: false,
  });
  const [dirty, setDirty] = useState(false);

  const loadConfig = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await getLogsStorageConfig();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setConfig(result.data);
      setRetentionDays(result.data.retention_days.toString());
      setLogFormat(result.data.log_format);
      setCompression(result.data.compression);
      setPartitionBy(result.data.partition_by);
      setSources(result.data.sources);
      setDirty(false);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadConfig();
  }, [loadConfig]);

  const handleCreateBucket = async (
    data: StorageBucketCreate | StorageBucketUpdate
  ) => {
    const bucketData = {
      ...(data as StorageBucketCreate),
      category: "logs" as const,
      warehouse_prefix: "logs",
      tiers: [],
    };
    const result = await createStorageBucket(bucketData);
    if (result.error) {
      setError(result.error);
      throw new Error(result.error);
    }
    setSuccess("Log storage bucket created successfully");
    setTimeout(() => setSuccess(null), 3000);
    loadConfig();
  };

  const handleSaveSettings = async () => {
    if (!config?.configured) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    const result = await updateLogsStorageConfig({
      retention_days: parseInt(retentionDays),
      log_format: logFormat,
      compression,
      partition_by: partitionBy,
      sources,
    });
    if (result.error) {
      setError(result.error);
    } else {
      setSuccess("Log settings saved successfully");
      setDirty(false);
      setTimeout(() => setSuccess(null), 3000);
      if (result.data) setConfig(result.data);
    }
    setSaving(false);
  };

  const handleTestConnection = async () => {
    if (!config?.bucket_id) return;
    const result = await testBucketConnectivity(config.bucket_id);
    if (result.data) {
      if (result.data.success) {
        setSuccess(result.data.message);
      } else {
        setError(result.data.message);
      }
      setTimeout(() => { setSuccess(null); setError(null); }, 5000);
    }
  };

  const markDirty = () => setDirty(true);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-8">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-medium">Workload Logs Storage</h3>
          <p className="text-sm text-muted-foreground">
            Configure S3 storage for workload execution logs.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={loadConfig}>
          <RefreshCw className="mr-2 h-4 w-4" />
          Refresh
        </Button>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {success && (
        <Alert className="border-green-500">
          <CheckCircle2 className="h-4 w-4 text-green-600" />
          <AlertDescription className="text-green-600">
            {success}
          </AlertDescription>
        </Alert>
      )}

      {/* Bucket Status */}
      <div className="border rounded-lg p-4">
        <div className="flex items-center gap-2 mb-2">
          <span
            className={`h-2 w-2 rounded-full ${
              config?.configured ? "bg-green-500" : "bg-yellow-500"
            }`}
          />
          <span className="text-sm font-medium">
            Status: {config?.configured ? "Configured" : "Not Configured"}
          </span>
          {config?.configured && config.bucket_name && (
            <Badge variant="outline" className="ml-2 font-mono text-xs">
              {config.bucket_name}
            </Badge>
          )}
        </div>
        <p className="text-sm text-muted-foreground mb-3">
          Workload logs will be stored in this bucket when log shipping is
          enabled. Logs from scheduled jobs, reactor workloads, and function
          executions will be automatically routed here.
        </p>
        {!config?.configured ? (
          <Button
            size="sm"
            onClick={() => setFormDialogOpen(true)}
          >
            <Plus className="mr-2 h-4 w-4" />
            Configure Log Storage
          </Button>
        ) : (
          <Button
            variant="outline"
            size="sm"
            onClick={handleTestConnection}
          >
            Test Connection
          </Button>
        )}
      </div>

      {/* Log Settings (only show when configured) */}
      {config?.configured && (
        <>
          <Separator />
          <div className="space-y-4">
            <h4 className="text-sm font-medium">Log Settings</h4>

            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label>Retention</Label>
                <Select
                  value={retentionDays}
                  onValueChange={(v) => { setRetentionDays(v); markDirty(); }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {RETENTION_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-2">
                <Label>Format</Label>
                <Select
                  value={logFormat}
                  onValueChange={(v) => { setLogFormat(v as LogFormat); markDirty(); }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FORMAT_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  {FORMAT_OPTIONS.find((o) => o.value === logFormat)?.description}
                </p>
              </div>

              <div className="space-y-2">
                <Label>Compression</Label>
                <Select
                  value={compression}
                  onValueChange={(v) => { setCompression(v as LogCompression); markDirty(); }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {COMPRESSION_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-2">
                <Label>Partition By</Label>
                <Select
                  value={partitionBy}
                  onValueChange={(v) => { setPartitionBy(v as LogPartition); markDirty(); }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PARTITION_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  {PARTITION_OPTIONS.find((o) => o.value === partitionBy)?.description}
                </p>
              </div>
            </div>
          </div>

          <Separator />

          {/* Workload Source Toggles */}
          <div className="space-y-4">
            <h4 className="text-sm font-medium">
              Workload Sources
            </h4>
            <p className="text-sm text-muted-foreground">
              Choose which workloads send logs to this bucket.
            </p>
            <div className="grid grid-cols-2 gap-3">
              {Object.entries(SOURCE_LABELS).map(([key, { label, disabled }]) => (
                <div
                  key={key}
                  className="flex items-center justify-between rounded-lg border p-3"
                >
                  <div className="flex items-center gap-2">
                    <ScrollText className="h-4 w-4 text-muted-foreground" />
                    <span className="text-sm">{label}</span>
                    {disabled && (
                      <Badge variant="outline" className="text-xs">
                        Coming soon
                      </Badge>
                    )}
                  </div>
                  <Switch
                    checked={sources[key] ?? false}
                    onCheckedChange={(checked) => {
                      setSources((prev) => ({ ...prev, [key]: checked }));
                      markDirty();
                    }}
                    disabled={disabled}
                  />
                </div>
              ))}
            </div>
          </div>

          {/* Save Button */}
          {dirty && (
            <div className="flex justify-end">
              <Button onClick={handleSaveSettings} disabled={saving}>
                {saving ? (
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                ) : (
                  <Save className="mr-2 h-4 w-4" />
                )}
                Save Settings
              </Button>
            </div>
          )}
        </>
      )}

      {/* Create Bucket Dialog */}
      <BucketFormDialog
        open={formDialogOpen}
        onOpenChange={setFormDialogOpen}
        bucket={null}
        onSubmit={handleCreateBucket}
      />
    </div>
  );
}
