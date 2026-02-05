"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { AlertCircle, HardDrive } from "lucide-react";
import { BackupDialog } from "./backup-dialog";
import type { DatabaseInfo, DatabaseStatus } from "@/types/databases";

interface DatabaseListProps {
  databases: DatabaseInfo[];
}

function StatusBadge({ status, error }: { status: DatabaseStatus; error: string | null }) {
  const statusConfig = {
    online: {
      variant: "default" as const,
      className: "bg-green-500/10 text-green-600 border-green-500/20 hover:bg-green-500/20",
      dot: "bg-green-500",
      label: "Online",
    },
    offline: {
      variant: "default" as const,
      className: "bg-red-500/10 text-red-600 border-red-500/20 hover:bg-red-500/20",
      dot: "bg-red-500",
      label: "Offline",
    },
    degraded: {
      variant: "default" as const,
      className: "bg-yellow-500/10 text-yellow-600 border-yellow-500/20 hover:bg-yellow-500/20",
      dot: "bg-yellow-500",
      label: "Degraded",
    },
  };

  const config = statusConfig[status];

  const badge = (
    <Badge variant={config.variant} className={config.className}>
      <span className={`h-2 w-2 rounded-full ${config.dot} mr-1.5`} />
      {config.label}
    </Badge>
  );

  if (error && status !== "online") {
    return (
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <div className="flex items-center gap-1.5">
              {badge}
              <AlertCircle className="h-4 w-4 text-muted-foreground" />
            </div>
          </TooltipTrigger>
          <TooltipContent side="top" className="max-w-xs">
            <p className="text-xs">{error}</p>
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
  }

  return badge;
}

function ConnectionsCell({
  active,
  max,
}: {
  active: number | null;
  max: number | null;
}) {
  if (active === null || max === null) {
    return <span className="text-muted-foreground">N/A</span>;
  }

  const usage = (active / max) * 100;
  const colorClass =
    usage > 80
      ? "text-red-600"
      : usage > 50
      ? "text-yellow-600"
      : "text-foreground";

  return <span className={colorClass}>{active}/{max}</span>;
}

export function DatabaseList({ databases }: DatabaseListProps) {
  const [selectedDatabase, setSelectedDatabase] = useState<DatabaseInfo | null>(null);
  const [backupDialogOpen, setBackupDialogOpen] = useState(false);

  const handleOpenBackups = (db: DatabaseInfo) => {
    setSelectedDatabase(db);
    setBackupDialogOpen(true);
  };

  return (
    <>
      <div className="overflow-x-auto rounded-md border">
        <Table className="min-w-[600px]">
          <TableHeader>
            <TableRow>
              <TableHead>Database</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Connections</TableHead>
              <TableHead>Size</TableHead>
              <TableHead>Tables</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {databases.map((db) => (
              <TableRow key={db.id}>
                <TableCell>
                  <div>
                    <p className="font-medium">{db.name}</p>
                    <p className="text-xs text-muted-foreground">
                      {db.host}:{db.port}/{db.database}
                    </p>
                  </div>
                </TableCell>
                <TableCell className="text-muted-foreground text-sm">
                  {db.role}
                </TableCell>
                <TableCell>
                  <StatusBadge status={db.status} error={db.error} />
                </TableCell>
                <TableCell>
                  <ConnectionsCell
                    active={db.metrics?.active_connections ?? null}
                    max={db.metrics?.max_connections ?? null}
                  />
                </TableCell>
                <TableCell>
                  {db.metrics?.database_size_formatted || (
                    <span className="text-muted-foreground">N/A</span>
                  )}
                </TableCell>
                <TableCell>
                  {db.metrics?.tables_count ?? (
                    <span className="text-muted-foreground">N/A</span>
                  )}
                </TableCell>
                <TableCell className="text-right">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleOpenBackups(db)}
                  >
                    <HardDrive className="h-4 w-4 mr-1.5" />
                    Backups
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <BackupDialog
        database={selectedDatabase}
        open={backupDialogOpen}
        onOpenChange={setBackupDialogOpen}
      />
    </>
  );
}
