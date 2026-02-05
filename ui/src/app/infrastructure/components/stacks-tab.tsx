"use client";

import { useState, useEffect, useCallback } from "react";
import {
  CheckCircle2,
  CircleDot,
  Layers,
  Loader2,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { listStacks } from "@/lib/infrastructure-api";
import type { DockerStack } from "@/types/infrastructure";

interface StacksTabProps {
  onSelectStack?: (stackName: string) => void;
}

export function StacksTab({ onSelectStack }: StacksTabProps) {
  const [stacks, setStacks] = useState<DockerStack[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const loadStacks = useCallback(async () => {
    const result = await listStacks();
    if (result.data) {
      setStacks(result.data.stacks);
      setError(null);
    } else {
      setError(result.error || "Failed to load stacks");
    }
    setLoading(false);
  }, []);

  // Initial load
  useEffect(() => {
    loadStacks();
  }, [loadStacks]);

  // Auto-refresh polling
  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(loadStacks, 5000);
    return () => clearInterval(interval);
  }, [autoRefresh, loadStacks]);

  const getStatusIcon = (status: string) => {
    switch (status) {
      case "running":
        return <CheckCircle2 className="h-4 w-4 text-green-500" />;
      case "partial":
        return <CircleDot className="h-4 w-4 text-yellow-500" />;
      case "stopped":
        return <XCircle className="h-4 w-4 text-red-500" />;
      default:
        return <CircleDot className="h-4 w-4 text-gray-500" />;
    }
  };

  const getStatusBadge = (status: string) => {
    const variants: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
      running: "default",
      partial: "secondary",
      stopped: "destructive",
    };
    return (
      <Badge variant={variants[status] || "outline"}>
        {status.charAt(0).toUpperCase() + status.slice(1)}
      </Badge>
    );
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <Skeleton className="h-8 w-48" />
          <Skeleton className="h-9 w-24" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {[1, 2, 3].map((i) => (
            <Card key={i}>
              <CardHeader className="pb-2">
                <Skeleton className="h-5 w-32" />
                <Skeleton className="h-4 w-24" />
              </CardHeader>
              <CardContent>
                <Skeleton className="h-12 w-full" />
              </CardContent>
            </Card>
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <Card>
        <CardContent className="py-8">
          <div className="text-center space-y-4">
            <XCircle className="h-12 w-12 mx-auto text-destructive" />
            <div>
              <h3 className="font-medium">Failed to Load Stacks</h3>
              <p className="text-sm text-muted-foreground">{error}</p>
            </div>
            <Button onClick={loadStacks} variant="outline">
              <RefreshCw className="h-4 w-4 mr-2" />
              Retry
            </Button>
          </div>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="text-sm text-muted-foreground">
          {stacks.length} {stacks.length === 1 ? "stack" : "stacks"} found
        </div>
        <div className="flex items-center gap-4">
          <div className="flex items-center space-x-2">
            <Switch
              id="auto-refresh"
              checked={autoRefresh}
              onCheckedChange={setAutoRefresh}
            />
            <Label htmlFor="auto-refresh" className="text-sm">
              Auto-refresh
            </Label>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={loadStacks}
            disabled={loading}
          >
            <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </div>

      {/* Stack Grid */}
      {stacks.length === 0 ? (
        <Card>
          <CardContent className="py-8">
            <div className="text-center space-y-2">
              <Layers className="h-12 w-12 mx-auto text-muted-foreground" />
              <h3 className="font-medium">No Docker Compose Stacks</h3>
              <p className="text-sm text-muted-foreground">
                No containers with Docker Compose labels were found.
              </p>
            </div>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {stacks.map((stack) => (
            <Card
              key={stack.name}
              className="cursor-pointer hover:border-primary transition-colors"
              onClick={() => onSelectStack?.(stack.name)}
            >
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between">
                  <CardTitle className="text-lg flex items-center gap-2">
                    <Layers className="h-5 w-5" />
                    {stack.name}
                  </CardTitle>
                  {getStatusIcon(stack.status)}
                </div>
                <CardDescription>
                  {stack.services_count} {stack.services_count === 1 ? "service" : "services"}
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    {getStatusBadge(stack.status)}
                  </div>
                  <div className="text-sm text-muted-foreground">
                    {stack.running_count}/{stack.services_count} running
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
