"use client";

import { useState, useEffect, useCallback } from "react";
import {
  Database,
  Upload,
  Workflow,
  Search,
  BarChart3,
  FileText,
  Clock,
  Code,
  FileCode,
  Settings,
  Users,
  Shield,
  AlertTriangle,
  RefreshCw,
  Lock,
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getEndpointPolicies,
  updateEndpointPolicy,
} from "@/lib/endpoint-security-api";
import type {
  AuthMode,
  EndpointPolicySummary,
} from "@/types/endpoint-security";
import { MODULE_METADATA, getAuthModeLabel, getAuthModeColor } from "@/types/endpoint-security";
import { useAuth } from "@/components/auth/auth-provider";

// Icon mapping
const moduleIcons: Record<string, React.ReactNode> = {
  catalog: <Database className="h-4 w-4" />,
  ingestion: <Upload className="h-4 w-4" />,
  wrangling: <Workflow className="h-4 w-4" />,
  query: <Search className="h-4 w-4" />,
  bi: <BarChart3 className="h-4 w-4" />,
  logs: <FileText className="h-4 w-4" />,
  scheduler: <Clock className="h-4 w-4" />,
  functions: <Code className="h-4 w-4" />,
  gists: <FileCode className="h-4 w-4" />,
  configurations: <Settings className="h-4 w-4" />,
  user_management: <Users className="h-4 w-4" />,
};

interface EndpointSecurityProps {
  authEnabled?: boolean;
}

export function EndpointSecurity({ authEnabled }: EndpointSecurityProps) {
  const { authEnabled: contextAuthEnabled } = useAuth();
  const isAuthEnabled = authEnabled ?? contextAuthEnabled;

  const [policies, setPolicies] = useState<EndpointPolicySummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState<string | null>(null);

  const loadPolicies = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await getEndpointPolicies();
      setPolicies(response.policies);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load policies");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPolicies();
  }, [loadPolicies]);

  const handleAuthModeChange = async (module: string, newMode: AuthMode) => {
    // Store original state for rollback
    const originalPolicies = policies;
    const originalPolicy = policies.find((p) => p.module === module);

    setUpdating(module);
    setError(null);

    // Optimistic update
    setPolicies((prev) =>
      prev.map((p) =>
        p.module === module ? { ...p, auth_mode: newMode, updated_at: new Date().toISOString() } : p
      )
    );

    try {
      await updateEndpointPolicy(module, newMode);
      // Success - optimistic update is correct
    } catch (err) {
      // Rollback on error
      setPolicies(originalPolicies);
      setError(err instanceof Error ? err.message : "Failed to update policy");
    } finally {
      setUpdating(null);
    }
  };

  const formatDate = (dateStr: string) => {
    return new Date(dateStr).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-12 w-full" />
        <Skeleton className="h-12 w-full" />
        <Skeleton className="h-12 w-full" />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Warning when auth is disabled */}
      {!isAuthEnabled && (
        <Alert className="border-amber-500/50 bg-amber-500/10">
          <AlertTriangle className="h-4 w-4 text-amber-500" />
          <AlertDescription className="text-amber-500">
            Authentication is currently <strong>disabled</strong>. All endpoints are public regardless of
            these settings. Enable the <code className="bg-muted px-1 py-0.5 rounded">auth_enabled</code>{" "}
            feature flag to enforce endpoint authentication.
          </AlertDescription>
        </Alert>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <div className="flex items-center justify-between">
        <div className="text-sm text-muted-foreground">
          Configure authentication requirements for each API module.
        </div>
        <Button variant="outline" size="sm" onClick={loadPolicies} disabled={loading}>
          <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      <div className="overflow-x-auto border rounded-lg">
        <Table className="min-w-[600px]">
          <TableHeader>
            <TableRow>
              <TableHead className="w-[200px]">Module</TableHead>
              <TableHead className="w-[300px]">Description</TableHead>
              <TableHead className="w-[200px]">Authentication</TableHead>
              <TableHead className="w-[150px]">Last Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {policies.map((policy) => {
              const meta = MODULE_METADATA[policy.module];
              const isProtected = policy.is_protected;
              const isUpdating = updating === policy.module;

              return (
                <TableRow key={policy.module}>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      {moduleIcons[policy.module] || <Shield className="h-4 w-4" />}
                      <span className="font-medium">{meta?.label || policy.module}</span>
                      {isProtected && (
                        <span title="Protected module">
                          <Lock className="h-3 w-3 text-muted-foreground" />
                        </span>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {meta?.description || policy.description || "-"}
                  </TableCell>
                  <TableCell>
                    {isProtected ? (
                      <Badge variant="secondary" className="bg-muted">
                        <Lock className="h-3 w-3 mr-1" />
                        Key Required (Protected)
                      </Badge>
                    ) : (
                      <Select
                        value={policy.auth_mode}
                        onValueChange={(value: AuthMode) => handleAuthModeChange(policy.module, value)}
                        disabled={isUpdating || !isAuthEnabled}
                      >
                        <SelectTrigger className="w-[180px]">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="key_auth">
                            <div className="flex items-center gap-2">
                              <Shield className="h-4 w-4 text-green-500" />
                              Key Required
                            </div>
                          </SelectItem>
                          <SelectItem value="no_auth">
                            <div className="flex items-center gap-2">
                              <AlertTriangle className="h-4 w-4 text-amber-500" />
                              No Authentication
                            </div>
                          </SelectItem>
                        </SelectContent>
                      </Select>
                    )}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {formatDate(policy.updated_at)}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>

      <div className="text-xs text-muted-foreground space-y-1">
        <p>
          <Shield className="h-3 w-3 inline mr-1 text-green-500" />
          <strong>Key Required</strong>: Requests must include a valid API key or JWT token.
        </p>
        <p>
          <AlertTriangle className="h-3 w-3 inline mr-1 text-amber-500" />
          <strong>No Authentication</strong>: Endpoint is publicly accessible (read-only access).
        </p>
        <p>
          <Lock className="h-3 w-3 inline mr-1" />
          <strong>Protected</strong>: Module cannot be set to public for security reasons.
        </p>
      </div>
    </div>
  );
}
