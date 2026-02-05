"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ReactorStatusBadge } from "./reactor-status-badge";
import {
  Loader2,
  Server,
  MoreVertical,
  Power,
  PowerOff,
  Trash2,
  Activity,
  Cpu,
  HardDrive,
} from "lucide-react";
import type { ReactorSummary } from "@/types/reactor";

interface ReactorListProps {
  reactors: ReactorSummary[];
  loading: boolean;
  onSelectReactor: (reactor: ReactorSummary) => void;
  onDrainReactor: (reactorId: string) => Promise<void>;
  onDeregisterReactor: (reactorId: string) => Promise<void>;
}

function formatLastHeartbeat(dateString: string | null): string {
  if (!dateString) return "Never";
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffSecs = Math.floor(diffMs / 1000);
  const diffMins = Math.floor(diffMs / 60000);

  if (diffSecs < 60) return `${diffSecs}s ago`;
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMs / 3600000);
  if (diffHours < 24) return `${diffHours}h ago`;
  return date.toLocaleDateString();
}

function ReactorTableRow({
  reactor,
  onSelect,
  onDrain,
  onDeregister,
}: {
  reactor: ReactorSummary;
  onSelect: () => void;
  onDrain: () => Promise<void>;
  onDeregister: () => Promise<void>;
}) {
  const [isLoading, setIsLoading] = useState(false);

  const handleAction = async (action: () => Promise<void>) => {
    setIsLoading(true);
    try {
      await action();
    } finally {
      setIsLoading(false);
    }
  };

  const successRate =
    reactor.jobs_completed + reactor.jobs_failed > 0
      ? Math.round(
          (reactor.jobs_completed / (reactor.jobs_completed + reactor.jobs_failed)) * 100
        )
      : null;

  return (
    <TableRow className="cursor-pointer hover:bg-muted/50" onClick={onSelect}>
      {/* Name & ID */}
      <TableCell>
        <div className="flex items-center gap-3">
          <div className="p-1.5 rounded-md bg-primary/10">
            <Server className="h-4 w-4 text-primary" />
          </div>
          <div>
            <div className="font-medium">{reactor.name}</div>
            <div className="text-xs text-muted-foreground font-mono">
              {reactor.reactor_id}
            </div>
          </div>
        </div>
      </TableCell>

      {/* Status */}
      <TableCell>
        <ReactorStatusBadge status={reactor.status} size="sm" />
      </TableCell>

      {/* Current Jobs */}
      <TableCell>
        <div className="flex items-center gap-1.5">
          <Activity className="h-3.5 w-3.5 text-muted-foreground" />
          <span className="text-sm">{reactor.current_jobs}</span>
        </div>
      </TableCell>

      {/* Completed */}
      <TableCell className="text-sm text-muted-foreground">
        {reactor.jobs_completed.toLocaleString()}
      </TableCell>

      {/* Failed */}
      <TableCell className="text-sm text-muted-foreground">
        {reactor.jobs_failed.toLocaleString()}
      </TableCell>

      {/* Success Rate */}
      <TableCell>
        {successRate !== null ? (
          <span
            className={`text-sm ${
              successRate >= 90
                ? "text-green-600 dark:text-green-400"
                : successRate >= 50
                ? "text-yellow-600 dark:text-yellow-400"
                : "text-red-600 dark:text-red-400"
            }`}
          >
            {successRate}%
          </span>
        ) : (
          <span className="text-sm text-muted-foreground">-</span>
        )}
      </TableCell>

      {/* Last Heartbeat */}
      <TableCell className="text-sm text-muted-foreground">
        {formatLastHeartbeat(reactor.last_heartbeat_at)}
      </TableCell>

      {/* Actions */}
      <TableCell>
        <DropdownMenu>
          <DropdownMenuTrigger asChild onClick={(e) => e.stopPropagation()}>
            <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Reactor actions">
              <MoreVertical className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem
              onClick={(e) => {
                e.stopPropagation();
                onSelect();
              }}
            >
              <Activity className="h-4 w-4 mr-2" />
              View Details
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            {reactor.status === "active" && (
              <DropdownMenuItem
                onClick={(e) => {
                  e.stopPropagation();
                  handleAction(onDrain);
                }}
                disabled={isLoading}
              >
                <PowerOff className="h-4 w-4 mr-2" />
                Drain
              </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="text-red-600 focus:text-red-600"
              onClick={(e) => {
                e.stopPropagation();
                handleAction(onDeregister);
              }}
              disabled={isLoading}
            >
              <Trash2 className="h-4 w-4 mr-2" />
              Deregister
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </TableCell>
    </TableRow>
  );
}

export function ReactorList({
  reactors,
  loading,
  onSelectReactor,
  onDrainReactor,
  onDeregisterReactor,
}: ReactorListProps) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (reactors.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
        <Server className="h-16 w-16 mb-4 opacity-50" />
        <h3 className="text-lg font-medium">No reactors registered</h3>
        <p className="text-sm">Start a reactor to process distributed workloads</p>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto border rounded-lg">
      <Table className="min-w-[600px]">
        <TableHeader>
          <TableRow>
            <TableHead className="w-[280px]">Reactor</TableHead>
            <TableHead className="w-[100px]">Status</TableHead>
            <TableHead className="w-[100px]">Active</TableHead>
            <TableHead className="w-[100px]">Completed</TableHead>
            <TableHead className="w-[80px]">Failed</TableHead>
            <TableHead className="w-[80px]">Success</TableHead>
            <TableHead className="w-[120px]">Heartbeat</TableHead>
            <TableHead className="w-[60px]"></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {reactors.map((reactor) => (
            <ReactorTableRow
              key={reactor.id}
              reactor={reactor}
              onSelect={() => onSelectReactor(reactor)}
              onDrain={() => onDrainReactor(reactor.reactor_id)}
              onDeregister={() => onDeregisterReactor(reactor.reactor_id)}
            />
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
