"use client";

import { useEffect, useState } from "react";
import { getConfigHistory, rollbackConfig } from "@/lib/api";
import type { ConfigHistoryItem, ConfigRollbackRequest } from "@/types/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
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
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertCircle,
  ArrowLeft,
  History,
  Loader2,
  RotateCcw,
} from "lucide-react";

interface ConfigHistoryProps {
  configKey: string;
  onBack?: () => void;
}

const CHANGE_TYPE_COLORS: Record<string, string> = {
  create: "bg-green-500",
  update: "bg-blue-500",
  delete: "bg-red-500",
  rollback: "bg-amber-500",
};

export function ConfigHistory({ configKey, onBack }: ConfigHistoryProps) {
  const [history, setHistory] = useState<ConfigHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [environment, setEnvironment] = useState<string | undefined>(undefined);

  // Rollback dialog
  const [rollbackDialogOpen, setRollbackDialogOpen] = useState(false);
  const [selectedVersion, setSelectedVersion] = useState<ConfigHistoryItem | null>(null);
  const [rollbackReason, setRollbackReason] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const fetchHistory = async () => {
    setLoading(true);
    setError(null);
    const result = await getConfigHistory(configKey, environment, 100);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setHistory(result.data);
    }
    setLoading(false);
  };

  useEffect(() => {
    fetchHistory();
  }, [configKey, environment]);

  const handleRollback = async () => {
    if (!selectedVersion) return;
    setSubmitting(true);

    const request: ConfigRollbackRequest = {
      version: selectedVersion.version,
      reason: rollbackReason || undefined,
    };

    const result = await rollbackConfig(
      configKey,
      request,
      selectedVersion.environment
    );

    if (result.error) {
      setError(result.error);
    } else {
      setRollbackDialogOpen(false);
      setRollbackReason("");
      setSelectedVersion(null);
      fetchHistory();
    }
    setSubmitting(false);
  };

  const openRollbackDialog = (item: ConfigHistoryItem) => {
    setSelectedVersion(item);
    setRollbackReason("");
    setRollbackDialogOpen(true);
  };

  const formatValue = (value: unknown): string => {
    if (value === null || value === undefined) return "-";
    if (typeof value === "string") return value;
    return JSON.stringify(value, null, 2);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-4">
          {onBack && (
            <Button variant="ghost" size="sm" onClick={onBack}>
              <ArrowLeft className="mr-2 h-4 w-4" />
              Back
            </Button>
          )}
          <div className="flex items-center gap-2">
            <History className="h-5 w-5" />
            <h3 className="text-lg font-medium">
              History: <code className="text-sm">{configKey}</code>
            </h3>
          </div>
        </div>
        <div className="flex items-center gap-4">
          <Label>Environment</Label>
          <Select
            value={environment || "all"}
            onValueChange={(v) => setEnvironment(v === "all" ? undefined : v)}
          >
            <SelectTrigger className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Environments</SelectItem>
              <SelectItem value="production">Production</SelectItem>
              <SelectItem value="staging">Staging</SelectItem>
              <SelectItem value="development">Development</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
      ) : history.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No history found for this configuration.
        </div>
      ) : (
        <div className="overflow-x-auto border rounded-lg">
          <Table className="min-w-[600px]">
            <TableHeader>
              <TableRow>
                <TableHead>Version</TableHead>
                <TableHead>Change Type</TableHead>
                <TableHead>Environment</TableHead>
                <TableHead>Value</TableHead>
                <TableHead>Changed By</TableHead>
                <TableHead>Changed At</TableHead>
                <TableHead>Reason</TableHead>
                <TableHead className="w-24"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {history.map((item) => (
                <TableRow key={item.id}>
                  <TableCell className="font-mono">v{item.version}</TableCell>
                  <TableCell>
                    <Badge className={CHANGE_TYPE_COLORS[item.change_type]}>
                      {item.change_type}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline">{item.environment}</Badge>
                  </TableCell>
                  <TableCell className="font-mono text-sm max-w-xs">
                    <div className="truncate" title={formatValue(item.config_value)}>
                      {formatValue(item.config_value)}
                    </div>
                    {item.previous_value !== null && item.previous_value !== undefined && (
                      <div className="text-xs text-muted-foreground mt-1">
                        Previous: {formatValue(item.previous_value)}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>{item.changed_by}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {new Date(item.changed_at).toLocaleString()}
                  </TableCell>
                  <TableCell className="max-w-xs truncate">
                    {item.change_reason || "-"}
                  </TableCell>
                  <TableCell>
                    {item.change_type !== "delete" && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => openRollbackDialog(item)}
                      >
                        <RotateCcw className="mr-1 h-3 w-3" />
                        Rollback
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Rollback Dialog */}
      <Dialog open={rollbackDialogOpen} onOpenChange={setRollbackDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rollback Configuration</DialogTitle>
            <DialogDescription>
              Rollback {configKey} to version {selectedVersion?.version} in{" "}
              {selectedVersion?.environment}?
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="p-4 bg-muted rounded-lg">
              <Label className="text-sm">Value to restore:</Label>
              <pre className="mt-2 text-sm font-mono whitespace-pre-wrap">
                {formatValue(selectedVersion?.config_value)}
              </pre>
            </div>
            <div className="space-y-2">
              <Label htmlFor="rollback-reason">Rollback Reason</Label>
              <Input
                id="rollback-reason"
                placeholder="Why are you rolling back?"
                value={rollbackReason}
                onChange={(e) => setRollbackReason(e.target.value)}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRollbackDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleRollback} disabled={submitting}>
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Rollback
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
