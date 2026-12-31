"use client";

import { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/button";
import { RefreshCw, Loader2 } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { getDatabaseStatus } from "@/lib/databases-api";
import { DatabaseStatusCard } from "./database-status-card";
import { BackupCard } from "./backup-card";
import { DatabaseList } from "./database-list";
import type { DatabaseStatusResponse } from "@/types/databases";

export function DatabasesTab() {
  const [data, setData] = useState<DatabaseStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    const result = await getDatabaseStatus();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setData(result.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      await loadStatus();
      setLoading(false);
    };
    load();
  }, [loadStatus]);

  const handleRefresh = async () => {
    setRefreshing(true);
    await loadStatus();
    setRefreshing(false);
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header with Refresh */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-medium">Database Status</h3>
          <p className="text-sm text-muted-foreground">
            Health and metrics for platform databases
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={handleRefresh}
          disabled={refreshing}
        >
          <RefreshCw
            className={`h-4 w-4 mr-2 ${refreshing ? "animate-spin" : ""}`}
          />
          Refresh
        </Button>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {data && (
        <>
          {/* Health Overview Cards */}
          <DatabaseStatusCard
            databases={data.databases}
            overallStatus={data.overall_status}
          />

          {/* Database Details Table */}
          <DatabaseList databases={data.databases} />

          <BackupCard />

          {/* Last checked timestamp */}
          <p className="text-xs text-muted-foreground text-right">
            Last checked: {new Date(data.checked_at).toLocaleString()}
          </p>
        </>
      )}
    </div>
  );
}
