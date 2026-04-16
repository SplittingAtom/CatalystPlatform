"use client";

import { useState, useEffect, useCallback } from "react";
import { Plus, LayoutDashboard } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DashboardList } from "./dashboard-list";
import { DashboardEditorView } from "./editor";
import { InlineCreateDashboardCard } from "./inline-create-dashboard-card";
import { ShareDashboardDialog } from "./share-dashboard-dialog";
import { DashboardSearch } from "./dashboard-search";
import { listDashboards, deleteDashboard, duplicateDashboard, updateDashboard } from "@/lib/bi-api";
import type { DashboardSummary } from "@/types/bi";
import { CardGridSkeleton } from "@/components/ui/loading-skeletons";

type View = "list" | "edit";

export function BiTab() {
  const [view, setView] = useState<View>("list");
  const [dashboards, setDashboards] = useState<DashboardSummary[]>([]);
  const [filteredDashboards, setFilteredDashboards] = useState<DashboardSummary[]>([]);
  const [selectedDashboardId, setSelectedDashboardId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isInlineCreating, setIsInlineCreating] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [sharingDashboardId, setSharingDashboardId] = useState<string | null>(null);

  // Load dashboards
  const loadDashboards = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const result = await listDashboards({ limit: 100 });

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setDashboards(result.data.dashboards);
      setFilteredDashboards(result.data.dashboards);
    }

    setIsLoading(false);
  }, []);

  useEffect(() => {
    loadDashboards();
  }, [loadDashboards]);

  // Filter dashboards by search query
  useEffect(() => {
    if (!searchQuery.trim()) {
      setFilteredDashboards(dashboards);
    } else {
      const query = searchQuery.toLowerCase();
      setFilteredDashboards(
        dashboards.filter(
          (d) =>
            d.name.toLowerCase().includes(query) ||
            d.description?.toLowerCase().includes(query)
        )
      );
    }
  }, [searchQuery, dashboards]);

  // Handle dashboard creation
  const handleDashboardCreated = (dashboardId: string) => {
    setIsInlineCreating(false);
    loadDashboards();
    // Open the newly created dashboard
    setSelectedDashboardId(dashboardId);
    setView("edit");
  };

  // Handle dashboard selection
  const handleSelectDashboard = (dashboardId: string) => {
    setSelectedDashboardId(dashboardId);
    setView("edit");
  };

  // Handle dashboard deletion
  const handleDeleteDashboard = async (dashboardId: string) => {
    const result = await deleteDashboard(dashboardId);
    if (!result.error) {
      loadDashboards();
    }
  };

  // Handle dashboard duplication
  const handleDuplicateDashboard = async (dashboardId: string) => {
    const result = await duplicateDashboard(dashboardId);
    if (!result.error && result.data) {
      loadDashboards();
      // Open the duplicated dashboard
      setSelectedDashboardId(result.data.id);
      setView("edit");
    }
  };

  // Handle visibility toggle
  const handleToggleVisibility = async (dashboardId: string, isPublic: boolean) => {
    const result = await updateDashboard(dashboardId, { is_public: isPublic });
    if (!result.error) {
      loadDashboards();
    }
  };

  // Handle share
  const handleShareDashboard = useCallback((dashboardId: string) => {
    setSharingDashboardId(dashboardId);
  }, []);

  // Handle back to list
  const handleBackToList = () => {
    setSelectedDashboardId(null);
    setView("list");
    loadDashboards();
  };

  // Render editor view
  if (view === "edit" && selectedDashboardId) {
    return (
      <DashboardEditorView
        dashboardId={selectedDashboardId}
        onBack={handleBackToList}
      />
    );
  }

  // Render list view
  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-4">
          <h2 className="text-lg font-semibold flex items-center gap-2">
            <LayoutDashboard className="h-5 w-5" />
            Dashboards
          </h2>
          <DashboardSearch
            value={searchQuery}
            onChange={setSearchQuery}
            placeholder="Search dashboards..."
          />
        </div>
        <Button onClick={() => setIsInlineCreating(true)} disabled={isInlineCreating}>
          <Plus className="h-4 w-4 mr-2" />
          New Dashboard
        </Button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-auto">
        {isLoading ? (
          <div className="px-1">
            <CardGridSkeleton count={4} />
          </div>
        ) : error ? (
          <div className="flex items-center justify-center h-64">
            <div className="text-destructive">{error}</div>
          </div>
        ) : filteredDashboards.length === 0 && !isInlineCreating ? (
          <div className="flex flex-col items-center justify-center h-64 gap-4">
            <LayoutDashboard className="h-16 w-16 text-muted-foreground" />
            {searchQuery ? (
              <>
                <p className="text-muted-foreground">No dashboards match your search</p>
                <Button variant="outline" onClick={() => setSearchQuery("")}>
                  Clear Search
                </Button>
              </>
            ) : (
              <>
                <p className="text-muted-foreground">No dashboards yet</p>
                <Button onClick={() => setIsInlineCreating(true)}>
                  <Plus className="h-4 w-4 mr-2" />
                  Create Your First Dashboard
                </Button>
              </>
            )}
          </div>
        ) : (
          <DashboardList
            dashboards={filteredDashboards}
            onSelect={handleSelectDashboard}
            onDelete={handleDeleteDashboard}
            onDuplicate={handleDuplicateDashboard}
            onToggleVisibility={handleToggleVisibility}
            onShare={handleShareDashboard}
            createCard={
              isInlineCreating ? (
                <InlineCreateDashboardCard
                  onCreated={handleDashboardCreated}
                  onCancel={() => setIsInlineCreating(false)}
                />
              ) : undefined
            }
          />
        )}
      </div>

      {/* Share Dialog */}
      <ShareDashboardDialog
        dashboardId={sharingDashboardId ?? ""}
        open={sharingDashboardId !== null}
        onOpenChange={(open) => !open && setSharingDashboardId(null)}
      />
    </div>
  );
}
