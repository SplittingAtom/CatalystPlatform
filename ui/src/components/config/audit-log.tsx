"use client";

import { useEffect, useState } from "react";
import { getAuditLog } from "@/lib/api";
import type { AuditLogItem } from "@/types/config";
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
  ChevronLeft,
  ChevronRight,
  FileText,
  Loader2,
  Search,
} from "lucide-react";

const ACTION_COLORS: Record<string, string> = {
  create: "bg-green-500",
  read: "bg-gray-500",
  update: "bg-blue-500",
  delete: "bg-red-500",
  rollback: "bg-amber-500",
  toggle: "bg-purple-500",
};

export function AuditLog() {
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [total, setTotal] = useState(0);

  // Filters
  const [entityType, setEntityType] = useState<string | undefined>(undefined);
  const [entityKey, setEntityKey] = useState("");
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);

  const fetchLogs = async () => {
    setLoading(true);
    setError(null);
    const result = await getAuditLog({
      entity_type: entityType,
      entity_key: entityKey || undefined,
      limit,
      offset,
    });
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setLogs(result.data.logs);
      setTotal(result.data.total);
    }
    setLoading(false);
  };

  useEffect(() => {
    fetchLogs();
  }, [entityType, limit, offset]);

  const handleSearch = () => {
    setOffset(0);
    fetchLogs();
  };

  const formatValue = (value: unknown): string => {
    if (value === null || value === undefined) return "-";
    if (typeof value === "string") return value;
    return JSON.stringify(value);
  };

  const totalPages = Math.ceil(total / limit);
  const currentPage = Math.floor(offset / limit) + 1;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <FileText className="h-5 w-5" />
          <h3 className="text-lg font-medium">Audit Log</h3>
        </div>
        <div className="text-sm text-muted-foreground">
          {total} total entries
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-end gap-4 p-4 bg-muted/50 rounded-lg">
        <div className="space-y-2">
          <Label>Entity Type</Label>
          <Select
            value={entityType || "all"}
            onValueChange={(v) => {
              setEntityType(v === "all" ? undefined : v);
              setOffset(0);
            }}
          >
            <SelectTrigger className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Types</SelectItem>
              <SelectItem value="config">Config</SelectItem>
              <SelectItem value="feature_flag">Feature Flag</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-2 flex-1 max-w-xs">
          <Label>Entity Key</Label>
          <div className="flex gap-2">
            <Input
              placeholder="Filter by key..."
              value={entityKey}
              onChange={(e) => setEntityKey(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
            />
            <Button variant="outline" onClick={handleSearch}>
              <Search className="h-4 w-4" />
            </Button>
          </div>
        </div>
        <div className="space-y-2">
          <Label>Per Page</Label>
          <Select
            value={String(limit)}
            onValueChange={(v) => {
              setLimit(Number(v));
              setOffset(0);
            }}
          >
            <SelectTrigger className="w-24">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="25">25</SelectItem>
              <SelectItem value="50">50</SelectItem>
              <SelectItem value="100">100</SelectItem>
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
      ) : logs.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No audit log entries found.
        </div>
      ) : (
        <>
          <div className="overflow-x-auto border rounded-lg">
            <Table className="min-w-[600px]">
              <TableHeader>
                <TableRow>
                  <TableHead>Timestamp</TableHead>
                  <TableHead>Action</TableHead>
                  <TableHead>Entity Type</TableHead>
                  <TableHead>Entity Key</TableHead>
                  <TableHead>Actor</TableHead>
                  <TableHead>IP</TableHead>
                  <TableHead>Old Value</TableHead>
                  <TableHead>New Value</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {logs.map((log) => (
                  <TableRow key={log.id}>
                    <TableCell className="text-sm text-muted-foreground whitespace-nowrap">
                      {new Date(log.performed_at).toLocaleString()}
                    </TableCell>
                    <TableCell>
                      <Badge className={ACTION_COLORS[log.action]}>
                        {log.action}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline">{log.entity_type}</Badge>
                    </TableCell>
                    <TableCell className="font-mono text-sm">
                      {log.entity_key}
                    </TableCell>
                    <TableCell>{log.actor}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {log.actor_ip || "-"}
                    </TableCell>
                    <TableCell className="font-mono text-xs max-w-xs">
                      <div className="truncate" title={formatValue(log.old_value)}>
                        {formatValue(log.old_value)}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs max-w-xs">
                      <div className="truncate" title={formatValue(log.new_value)}>
                        {formatValue(log.new_value)}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="flex items-center justify-between">
              <div className="text-sm text-muted-foreground">
                Showing {offset + 1} to {Math.min(offset + limit, total)} of {total}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage <= 1}
                  onClick={() => setOffset(Math.max(0, offset - limit))}
                >
                  <ChevronLeft className="h-4 w-4" />
                  Previous
                </Button>
                <span className="text-sm">
                  Page {currentPage} of {totalPages}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage >= totalPages}
                  onClick={() => setOffset(offset + limit)}
                >
                  Next
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
