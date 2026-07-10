"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import {
  CheckCircle2,
  Container,
  ExternalLink,
  FileText,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
  RotateCw,
  Search,
  Square,
  XCircle,
} from "lucide-react";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { listContainers, getContainerStats } from "@/lib/infrastructure-api";
import { ContainerLogsDialog } from "./container-logs-dialog";
import { ContainerActionDialog } from "./container-action-dialog";
import type { ContainerSummary, ContainerStats, ContainerAction } from "@/types/infrastructure";

interface ContainersTabProps {
  filterStack?: string;
  onClearStackFilter?: () => void;
}

export function ContainersTab({ filterStack, onClearStackFilter }: ContainersTabProps) {
  const [containers, setContainers] = useState<ContainerSummary[]>([]);
  const [containerStats, setContainerStats] = useState<Record<string, ContainerStats>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [selectedContainer, setSelectedContainer] = useState<ContainerSummary | null>(null);
  const [logsDialogOpen, setLogsDialogOpen] = useState(false);
  const [actionDialogOpen, setActionDialogOpen] = useState(false);
  const [selectedAction, setSelectedAction] = useState<ContainerAction>("restart");

  const loadContainers = useCallback(async () => {
    const result = await listContainers({
      stack: filterStack,
      all: true,
    });
    if (result.data) {
      setContainers(result.data.containers);
      setError(null);
    } else {
      setError(result.error || "Failed to load containers");
    }
    setLoading(false);
  }, [filterStack]);

  // Load stats for running containers
  const loadStats = useCallback(async () => {
    const runningContainers = containers.filter((c) => c.status === "running");
    const statsPromises = runningContainers.map(async (container) => {
      const result = await getContainerStats(container.id);
      if (result.data) {
        return { id: container.id, stats: result.data };
      }
      return null;
    });

    const results = await Promise.all(statsPromises);
    const newStats: Record<string, ContainerStats> = {};
    results.forEach((result) => {
      if (result) {
        newStats[result.id] = result.stats;
      }
    });
    setContainerStats(newStats);
  }, [containers]);

  // Initial load
  useEffect(() => {
    loadContainers();
  }, [loadContainers]);

  // Load stats when containers change
  useEffect(() => {
    if (containers.length > 0) {
      loadStats();
    }
  }, [containers, loadStats]);

  // Auto-refresh polling
  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(() => {
      loadContainers();
      loadStats();
    }, 3000);
    return () => clearInterval(interval);
  }, [autoRefresh, loadContainers, loadStats]);

  // Filter containers
  const filteredContainers = useMemo(() => {
    return containers.filter((container) => {
      // Search filter
      if (search) {
        const searchLower = search.toLowerCase();
        if (
          !container.name.toLowerCase().includes(searchLower) &&
          !container.image.toLowerCase().includes(searchLower) &&
          !(container.stack?.toLowerCase().includes(searchLower))
        ) {
          return false;
        }
      }

      // Status filter
      if (statusFilter !== "all" && container.status !== statusFilter) {
        return false;
      }

      return true;
    });
  }, [containers, search, statusFilter]);

  const getStatusIcon = (status: string) => {
    switch (status) {
      case "running":
        return <Play className="h-4 w-4 text-green-500" />;
      case "exited":
        return <Square className="h-4 w-4 text-red-500" />;
      case "paused":
        return <Pause className="h-4 w-4 text-yellow-500" />;
      case "restarting":
        return <RefreshCw className="h-4 w-4 text-blue-500 animate-spin" />;
      default:
        return <Container className="h-4 w-4 text-gray-500" />;
    }
  };

  const getHealthBadge = (health: string | null) => {
    if (!health) return null;
    const variants: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
      healthy: "default",
      unhealthy: "destructive",
      starting: "secondary",
    };
    return (
      <Badge variant={variants[health] || "outline"} className="text-xs">
        {health}
      </Badge>
    );
  };

  const formatPorts = (ports: string[]) => {
    if (ports.length === 0) return <span className="text-muted-foreground">-</span>;
    return (
      <div className="flex flex-wrap gap-1">
        {ports.slice(0, 3).map((port, i) => (
          <Badge key={i} variant="outline" className="text-xs font-mono">
            {port}
          </Badge>
        ))}
        {ports.length > 3 && (
          <Badge variant="outline" className="text-xs">
            +{ports.length - 3} more
          </Badge>
        )}
      </div>
    );
  };

  const handleViewLogs = (container: ContainerSummary) => {
    setSelectedContainer(container);
    setLogsDialogOpen(true);
  };

  const handleAction = (container: ContainerSummary, action: ContainerAction) => {
    setSelectedContainer(container);
    setSelectedAction(action);
    setActionDialogOpen(true);
  };

  const handleActionSuccess = () => {
    // Refresh container list after action
    loadContainers();
    loadStats();
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <Skeleton className="h-9 w-64" />
          <Skeleton className="h-9 w-24" />
        </div>
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Container</TableHead>
                  <TableHead>Image</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>CPU</TableHead>
                  <TableHead>Memory</TableHead>
                  <TableHead>Ports</TableHead>
                  <TableHead></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {[1, 2, 3, 4, 5].map((i) => (
                  <TableRow key={i}>
                    <TableCell><Skeleton className="h-5 w-32" /></TableCell>
                    <TableCell><Skeleton className="h-5 w-40" /></TableCell>
                    <TableCell><Skeleton className="h-5 w-20" /></TableCell>
                    <TableCell><Skeleton className="h-5 w-16" /></TableCell>
                    <TableCell><Skeleton className="h-5 w-16" /></TableCell>
                    <TableCell><Skeleton className="h-5 w-24" /></TableCell>
                    <TableCell><Skeleton className="h-8 w-8" /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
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
              <h3 className="font-medium">Failed to Load Containers</h3>
              <p className="text-sm text-muted-foreground">{error}</p>
            </div>
            <Button onClick={loadContainers} variant="outline">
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
      {/* Filters */}
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div className="flex items-center gap-4 flex-1">
          <div className="relative flex-1 max-w-sm">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search containers..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-9"
            />
          </div>
          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger className="w-[140px]">
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Status</SelectItem>
              <SelectItem value="running">Running</SelectItem>
              <SelectItem value="exited">Exited</SelectItem>
              <SelectItem value="paused">Paused</SelectItem>
              <SelectItem value="restarting">Restarting</SelectItem>
            </SelectContent>
          </Select>
          {filterStack && (
            <Badge variant="secondary" className="gap-1">
              Stack: {filterStack}
              <button
                onClick={onClearStackFilter}
                className="ml-1 hover:text-destructive"
              >
                <XCircle className="h-3 w-3" />
              </button>
            </Badge>
          )}
        </div>
        <div className="flex items-center gap-4">
          <div className="text-sm text-muted-foreground">
            {filteredContainers.length} of {containers.length} containers
          </div>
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
            onClick={() => {
              loadContainers();
              loadStats();
            }}
          >
            <RefreshCw className="h-4 w-4 mr-2" />
            Refresh
          </Button>
        </div>
      </div>

      {/* Container Table */}
      {filteredContainers.length === 0 ? (
        <Card>
          <CardContent className="py-8">
            <div className="text-center space-y-2">
              <Container className="h-12 w-12 mx-auto text-muted-foreground" />
              <h3 className="font-medium">No Containers Found</h3>
              <p className="text-sm text-muted-foreground">
                {search || statusFilter !== "all"
                  ? "No containers match your filters."
                  : "No Docker containers are running."}
              </p>
            </div>
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Container</TableHead>
                  <TableHead>Image</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="w-[100px]">CPU</TableHead>
                  <TableHead className="w-[100px]">Memory</TableHead>
                  <TableHead>Ports</TableHead>
                  <TableHead className="w-[60px]"></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredContainers.map((container) => {
                  const stats = containerStats[container.id];
                  return (
                    <TableRow key={container.id}>
                      <TableCell>
                        <div className="flex flex-col">
                          <div className="font-medium">{container.name}</div>
                          {container.stack && (
                            <div className="text-xs text-muted-foreground">
                              {container.stack}
                              {container.service && ` / ${container.service}`}
                            </div>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>
                        <code className="text-xs bg-muted px-1.5 py-0.5 rounded">
                          {container.image.length > 40
                            ? `${container.image.slice(0, 40)}...`
                            : container.image}
                        </code>
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          {getStatusIcon(container.status)}
                          <span className="capitalize">{container.status}</span>
                          {getHealthBadge(container.health)}
                        </div>
                      </TableCell>
                      <TableCell>
                        {container.status === "running" && stats ? (
                          <div className="flex items-center gap-2">
                            <Progress
                              value={stats.cpu_percent}
                              className="w-12 h-2"
                            />
                            <span className="text-xs text-muted-foreground w-12">
                              {stats.cpu_percent.toFixed(1)}%
                            </span>
                          </div>
                        ) : (
                          <span className="text-muted-foreground">-</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {container.status === "running" && stats ? (
                          <div className="flex items-center gap-2">
                            <Progress
                              value={stats.memory_percent}
                              className="w-12 h-2"
                            />
                            <span className="text-xs text-muted-foreground w-12">
                              {stats.memory_usage_mb.toFixed(0)} MB
                            </span>
                          </div>
                        ) : (
                          <span className="text-muted-foreground">-</span>
                        )}
                      </TableCell>
                      <TableCell>{formatPorts(container.ports)}</TableCell>
                      <TableCell>
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              variant="ghost"
                              size="sm"
                              aria-label={`Actions for ${container.name}`}
                            >
                              <MoreHorizontal className="h-4 w-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem
                              onClick={() => handleViewLogs(container)}
                            >
                              <FileText className="mr-2 h-4 w-4" />
                              View Logs
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            {container.status !== "running" && (
                              <DropdownMenuItem
                                onClick={() => handleAction(container, "start")}
                              >
                                <Play className="mr-2 h-4 w-4" />
                                Start
                              </DropdownMenuItem>
                            )}
                            {container.status === "running" && (
                              <>
                                <DropdownMenuItem
                                  onClick={() => handleAction(container, "restart")}
                                >
                                  <RotateCw className="mr-2 h-4 w-4" />
                                  Restart
                                </DropdownMenuItem>
                                <DropdownMenuItem
                                  className="text-destructive focus:text-destructive"
                                  onClick={() => handleAction(container, "stop")}
                                >
                                  <Square className="mr-2 h-4 w-4" />
                                  Stop
                                </DropdownMenuItem>
                              </>
                            )}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      {/* Logs Dialog */}
      <ContainerLogsDialog
        container={selectedContainer}
        open={logsDialogOpen}
        onOpenChange={setLogsDialogOpen}
      />

      {/* Action Dialog */}
      <ContainerActionDialog
        container={selectedContainer}
        action={selectedAction}
        open={actionDialogOpen}
        onOpenChange={setActionDialogOpen}
        onSuccess={handleActionSuccess}
      />
    </div>
  );
}
