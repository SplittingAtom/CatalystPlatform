"use client";

import { useState, useEffect } from "react";
import { Loader2, CheckCircle2, XCircle, AlertCircle, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type {
  StorageBucket,
  StorageBucketCreate,
  StorageBucketUpdate,
  StorageTier,
  BucketStatus,
  BucketConnectivityTestResult,
} from "@/types/storage";
import { testConnection } from "@/lib/api";

const ALL_TIERS: StorageTier[] = ["sandbox", "bronze", "silver", "gold"];
const ALL_STATUSES: BucketStatus[] = ["active", "readonly", "disabled"];

interface BucketFormDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  bucket: StorageBucket | null;
  onSubmit: (data: StorageBucketCreate | StorageBucketUpdate) => Promise<void>;
}

export function BucketFormDialog({
  open,
  onOpenChange,
  bucket,
  onSubmit,
}: BucketFormDialogProps) {
  const isEditing = bucket !== null;

  // Form state
  const [name, setName] = useState("");
  const [bucketName, setBucketName] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [region, setRegion] = useState("us-east-1");
  const [tiers, setTiers] = useState<StorageTier[]>([]);
  const [priority, setPriority] = useState("100");
  const [warehousePrefix, setWarehousePrefix] = useState("warehouse");
  const [isDefault, setIsDefault] = useState(false);
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState<BucketStatus>("active");
  const [accessKeyId, setAccessKeyId] = useState("");
  const [secretAccessKey, setSecretAccessKey] = useState("");
  const [changeReason, setChangeReason] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<BucketConnectivityTestResult | null>(null);

  // Reset form when dialog opens/closes or bucket changes
  useEffect(() => {
    if (open) {
      if (bucket) {
        setName(bucket.name);
        setBucketName(bucket.bucket_name);
        setEndpoint(bucket.endpoint);
        setRegion(bucket.region);
        setTiers(bucket.tiers);
        setPriority(String(bucket.priority));
        setWarehousePrefix(bucket.warehouse_prefix);
        setIsDefault(bucket.is_default);
        setDescription(bucket.description || "");
        setStatus(bucket.status);
        setAccessKeyId("");
        setSecretAccessKey("");
        setChangeReason("");
      } else {
        setName("");
        setBucketName("");
        setEndpoint("");
        setRegion("us-east-1");
        setTiers([]);
        setPriority("100");
        setWarehousePrefix("warehouse");
        setIsDefault(false);
        setDescription("");
        setStatus("active");
        setAccessKeyId("");
        setSecretAccessKey("");
        setChangeReason("");
        setTestResult(null);
      }
    }
  }, [open, bucket]);

  const handleTestConnection = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const response = await testConnection({
        bucket_name: bucketName,
        endpoint,
        region,
        warehouse_prefix: warehousePrefix,
        access_key_id: accessKeyId || undefined,
        secret_access_key: secretAccessKey || undefined,
      });
      if (response.error) {
        setTestResult({
          success: false,
          message: response.error,
          latency_ms: null,
          bucket_exists: null,
          can_read: null,
          can_write: null,
        });
      } else if (response.data) {
        setTestResult(response.data);
      }
    } catch (error) {
      setTestResult({
        success: false,
        message: error instanceof Error ? error.message : "Connection test failed",
        latency_ms: null,
        bucket_exists: null,
        can_read: null,
        can_write: null,
      });
    } finally {
      setTesting(false);
    }
  };

  const canTestConnection = () => {
    return bucketName.trim() !== "" && endpoint.trim() !== "";
  };

  const handleTierToggle = (tier: StorageTier) => {
    setTiers((prev) =>
      prev.includes(tier) ? prev.filter((t) => t !== tier) : [...prev, tier]
    );
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    try {
      if (isEditing) {
        const update: StorageBucketUpdate = {
          name: name !== bucket.name ? name : undefined,
          tiers,
          priority: Number(priority),
          status,
          warehouse_prefix: warehousePrefix,
          is_default: isDefault,
          description: description || undefined,
          change_reason: changeReason || undefined,
        };
        await onSubmit(update);
      } else {
        const create: StorageBucketCreate = {
          name,
          bucket_name: bucketName,
          endpoint,
          region,
          tiers,
          priority: Number(priority),
          warehouse_prefix: warehousePrefix,
          is_default: isDefault,
          description: description || undefined,
          access_key_id: accessKeyId || undefined,
          secret_access_key: secretAccessKey || undefined,
        };
        await onSubmit(create);
      }
      onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  };

  const isFormValid = () => {
    const priorityNum = Number(priority);
    const isPriorityValid = !isNaN(priorityNum) && priorityNum >= 1 && priorityNum <= 1000;

    if (isEditing) {
      return name.trim() !== "" && isPriorityValid;
    }
    return (
      name.trim() !== "" &&
      bucketName.trim() !== "" &&
      endpoint.trim() !== "" &&
      isPriorityValid
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {isEditing ? "Edit Storage Bucket" : "Add Storage Bucket"}
          </DialogTitle>
          <DialogDescription>
            {isEditing
              ? `Update configuration for ${bucket.name}`
              : "Configure a new S3 storage bucket for data storage."}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Name */}
          <div className="space-y-2">
            <Label htmlFor="name">Display Name *</Label>
            <Input
              id="name"
              placeholder="e.g., Production Data"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          {/* S3 Bucket Name (create only) */}
          {!isEditing && (
            <div className="space-y-2">
              <Label htmlFor="bucket_name">S3 Bucket Name *</Label>
              <Input
                id="bucket_name"
                placeholder="e.g., my-data-bucket"
                value={bucketName}
                onChange={(e) => setBucketName(e.target.value.toLowerCase())}
                className="font-mono"
              />
              <p className="text-xs text-muted-foreground">
                Lowercase letters, numbers, dots, and hyphens only
              </p>
            </div>
          )}

          {/* Endpoint (create only) */}
          {!isEditing && (
            <div className="space-y-2">
              <Label htmlFor="endpoint">S3 Endpoint *</Label>
              <Input
                id="endpoint"
                placeholder="e.g., http://minio:9000"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
              />
            </div>
          )}

          {/* Region */}
          {!isEditing && (
            <div className="space-y-2">
              <Label htmlFor="region">Region</Label>
              <Input
                id="region"
                placeholder="us-east-1"
                value={region}
                onChange={(e) => setRegion(e.target.value)}
              />
            </div>
          )}

          {/* Tiers */}
          <div className="space-y-2">
            <Label>Quality Tiers</Label>
            <div className="flex gap-4">
              {ALL_TIERS.map((tier) => (
                <div key={tier} className="flex items-center space-x-2">
                  <Checkbox
                    id={`tier-${tier}`}
                    checked={tiers.includes(tier)}
                    onCheckedChange={() => handleTierToggle(tier)}
                  />
                  <Label
                    htmlFor={`tier-${tier}`}
                    className="capitalize cursor-pointer"
                  >
                    {tier}
                  </Label>
                </div>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">
              Select which data quality tiers this bucket should serve
            </p>
          </div>

          {/* Priority */}
          <div className="space-y-2">
            <Label htmlFor="priority">Priority (1-1000)</Label>
            <Input
              id="priority"
              type="number"
              min="1"
              max="1000"
              value={priority}
              onChange={(e) => setPriority(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Lower numbers = higher priority for routing
            </p>
          </div>

          {/* Warehouse Prefix */}
          <div className="space-y-2">
            <Label htmlFor="warehouse_prefix">Warehouse Prefix</Label>
            <Input
              id="warehouse_prefix"
              placeholder="warehouse"
              value={warehousePrefix}
              onChange={(e) => setWarehousePrefix(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Path prefix within the bucket (e.g., warehouse)
            </p>
          </div>

          {/* Status (edit only) */}
          {isEditing && (
            <div className="space-y-2">
              <Label htmlFor="status">Status</Label>
              <Select
                value={status}
                onValueChange={(v) => setStatus(v as BucketStatus)}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {ALL_STATUSES.map((s) => (
                    <SelectItem key={s} value={s} className="capitalize">
                      {s}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}

          {/* Is Default */}
          <div className="flex items-center space-x-2">
            <Checkbox
              id="is_default"
              checked={isDefault}
              onCheckedChange={(checked) => setIsDefault(checked === true)}
            />
            <Label htmlFor="is_default" className="cursor-pointer">
              Set as default fallback bucket
            </Label>
          </div>

          {/* Credentials (create only) */}
          {!isEditing && (
            <div className="space-y-4 pt-2 border-t">
              <p className="text-sm font-medium">
                Custom Credentials (optional)
              </p>
              <p className="text-xs text-muted-foreground">
                Leave empty to use default credentials from environment
              </p>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label htmlFor="access_key_id">Access Key ID</Label>
                  <Input
                    id="access_key_id"
                    value={accessKeyId}
                    onChange={(e) => setAccessKeyId(e.target.value)}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="secret_access_key">Secret Access Key</Label>
                  <Input
                    id="secret_access_key"
                    type="password"
                    value={secretAccessKey}
                    onChange={(e) => setSecretAccessKey(e.target.value)}
                  />
                </div>
              </div>
            </div>
          )}

          {/* Test Connection (create only) */}
          {!isEditing && (
            <div className="space-y-3 pt-2 border-t">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium">Test Connection</p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleTestConnection}
                  disabled={testing || !canTestConnection()}
                >
                  {testing ? (
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  ) : (
                    <Zap className="mr-2 h-4 w-4" />
                  )}
                  {testing ? "Testing..." : "Test Connection"}
                </Button>
              </div>

              {testResult && (
                <Alert variant={testResult.success ? "default" : "destructive"}>
                  {testResult.success ? (
                    <CheckCircle2 className="h-4 w-4" />
                  ) : (
                    <XCircle className="h-4 w-4" />
                  )}
                  <AlertTitle>
                    {testResult.success ? "Connection Successful" : "Connection Failed"}
                  </AlertTitle>
                  <AlertDescription className="mt-2">
                    <p>{testResult.message}</p>
                    {testResult.latency_ms !== null && (
                      <p className="text-xs mt-1 opacity-70">
                        Latency: {testResult.latency_ms}ms
                      </p>
                    )}
                    {testResult.bucket_exists !== null && (
                      <div className="flex gap-4 mt-2 text-xs">
                        <span className={testResult.bucket_exists ? "text-green-600" : "text-red-600"}>
                          {testResult.bucket_exists ? "✓" : "✗"} Bucket exists
                        </span>
                        <span className={testResult.can_read ? "text-green-600" : "text-red-600"}>
                          {testResult.can_read ? "✓" : "✗"} Read access
                        </span>
                        <span className={testResult.can_write ? "text-green-600" : "text-red-600"}>
                          {testResult.can_write ? "✓" : "✗"} Write access
                        </span>
                      </div>
                    )}
                  </AlertDescription>
                </Alert>
              )}
            </div>
          )}

          {/* Description */}
          <div className="space-y-2">
            <Label htmlFor="description">Description</Label>
            <Textarea
              id="description"
              placeholder="Optional description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          {/* Change Reason (edit only) */}
          {isEditing && (
            <div className="space-y-2">
              <Label htmlFor="change_reason">Change Reason</Label>
              <Input
                id="change_reason"
                placeholder="Why are you making this change?"
                value={changeReason}
                onChange={(e) => setChangeReason(e.target.value)}
              />
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={submitting || !isFormValid()}>
            {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {isEditing ? "Save Changes" : "Create Bucket"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
