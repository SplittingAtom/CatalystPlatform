"use client";

import { useEffect, useState, useCallback } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileBox,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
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
  getUnstructuredStorageConfig,
  updateUnstructuredStorageConfig,
  createStorageBucket,
  testBucketConnectivity,
} from "@/lib/api";
import type {
  UnstructuredStorageConfig,
  StorageBucketCreate,
  StorageBucketUpdate,
} from "@/types/storage";

const FILE_SIZE_OPTIONS = [
  { value: "50", label: "50 MB" },
  { value: "100", label: "100 MB" },
  { value: "250", label: "250 MB" },
  { value: "500", label: "500 MB" },
  { value: "1024", label: "1 GB" },
  { value: "2048", label: "2 GB" },
  { value: "5120", label: "5 GB" },
];

const DEFAULT_EXTENSIONS = [
  "pdf", "csv", "json", "png", "jpg", "parquet", "zip",
];

export function UnstructuredDataConfig() {
  const [config, setConfig] = useState<UnstructuredStorageConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [formDialogOpen, setFormDialogOpen] = useState(false);

  // Local settings state
  const [maxFileSizeMb, setMaxFileSizeMb] = useState("500");
  const [extensions, setExtensions] = useState<string[]>(DEFAULT_EXTENSIONS);
  const [newExtension, setNewExtension] = useState("");
  const [publicRead, setPublicRead] = useState(false);
  const [dirty, setDirty] = useState(false);

  const loadConfig = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await getUnstructuredStorageConfig();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setConfig(result.data);
      setMaxFileSizeMb(result.data.max_file_size_mb.toString());
      setExtensions(result.data.allowed_extensions);
      setPublicRead(result.data.public_read);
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
      category: "unstructured" as const,
      warehouse_prefix: "data",
      tiers: [],
    };
    const result = await createStorageBucket(bucketData);
    if (result.error) {
      setError(result.error);
      throw new Error(result.error);
    }
    setSuccess("Unstructured storage bucket created successfully");
    setTimeout(() => setSuccess(null), 3000);
    loadConfig();
  };

  const handleSaveSettings = async () => {
    if (!config?.configured) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    const result = await updateUnstructuredStorageConfig({
      max_file_size_mb: parseInt(maxFileSizeMb),
      allowed_extensions: extensions,
      public_read: publicRead,
    });
    if (result.error) {
      setError(result.error);
    } else {
      setSuccess("Storage settings saved successfully");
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

  const addExtension = () => {
    const ext = newExtension.trim().toLowerCase().replace(/^\./, "");
    if (ext && !extensions.includes(ext)) {
      setExtensions((prev) => [...prev, ext]);
      setNewExtension("");
      setDirty(true);
    }
  };

  const removeExtension = (ext: string) => {
    setExtensions((prev) => prev.filter((e) => e !== ext));
    setDirty(true);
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
          <h3 className="text-lg font-medium">Unstructured Data Storage</h3>
          <p className="text-sm text-muted-foreground">
            Configure S3 storage for files, documents, and large objects.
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
          This bucket stores traditional files and large objects that don&apos;t
          belong in Iceberg tables — PDFs, images, CSV exports, ML models, and
          other unstructured data.
        </p>
        {!config?.configured ? (
          <Button
            size="sm"
            onClick={() => setFormDialogOpen(true)}
          >
            <Plus className="mr-2 h-4 w-4" />
            Configure Unstructured Storage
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

      {/* Storage Settings (only show when configured) */}
      {config?.configured && (
        <>
          <Separator />
          <div className="space-y-4">
            <h4 className="text-sm font-medium">Storage Settings</h4>

            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label>Max File Size</Label>
                <Select
                  value={maxFileSizeMb}
                  onValueChange={(v) => { setMaxFileSizeMb(v); markDirty(); }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FILE_SIZE_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-2">
                <Label>Public Read Access</Label>
                <div className="flex items-center gap-3 pt-1">
                  <Switch
                    checked={publicRead}
                    onCheckedChange={(checked) => {
                      setPublicRead(checked);
                      markDirty();
                    }}
                  />
                  <span className="text-sm text-muted-foreground">
                    {publicRead ? "Enabled" : "Disabled"}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground">
                  Allow unauthenticated read access for serving static assets.
                </p>
              </div>
            </div>
          </div>

          <Separator />

          {/* Allowed Extensions */}
          <div className="space-y-4">
            <h4 className="text-sm font-medium">Allowed File Extensions</h4>
            <div className="flex flex-wrap gap-2">
              {extensions.map((ext) => (
                <Badge
                  key={ext}
                  variant="secondary"
                  className="flex items-center gap-1 pl-2 pr-1"
                >
                  <FileBox className="h-3 w-3" />
                  .{ext}
                  <button
                    onClick={() => removeExtension(ext)}
                    className="ml-1 rounded-full p-0.5 hover:bg-muted"
                    aria-label={`Remove .${ext}`}
                  >
                    <X className="h-3 w-3" />
                  </button>
                </Badge>
              ))}
            </div>
            <div className="flex gap-2">
              <Input
                placeholder="Add extension (e.g., xlsx)"
                value={newExtension}
                onChange={(e) => setNewExtension(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addExtension();
                  }
                }}
                className="max-w-[200px]"
              />
              <Button
                variant="outline"
                size="sm"
                onClick={addExtension}
                disabled={!newExtension.trim()}
              >
                <Plus className="mr-1 h-4 w-4" />
                Add
              </Button>
            </div>
          </div>

          {/* Usage (placeholder for future integration) */}
          <Separator />
          <div className="space-y-4">
            <h4 className="text-sm font-medium">Usage</h4>
            <div className="grid grid-cols-3 gap-4">
              <div className="border rounded-lg p-3 text-center">
                <div className="text-sm text-muted-foreground">Total Size</div>
                <div className="text-lg font-medium">&mdash;</div>
              </div>
              <div className="border rounded-lg p-3 text-center">
                <div className="text-sm text-muted-foreground">Objects</div>
                <div className="text-lg font-medium">&mdash;</div>
              </div>
              <div className="border rounded-lg p-3 text-center text-sm text-muted-foreground flex items-center justify-center">
                Usage metrics available after Phase 5
              </div>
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
