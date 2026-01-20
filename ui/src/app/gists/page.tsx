"use client";

import { useState, useEffect, useCallback } from "react";
import { GistSidebar } from "@/components/gists/gist-sidebar";
import { GistList } from "@/components/gists/gist-list";
import { GistDetail } from "@/components/gists/gist-detail";
import { GistEditor } from "@/components/gists/gist-editor";
import { listGists, getGist, deleteGist, starGist, unstarGist } from "@/lib/gists-api";
import { ThemeProvider } from "@/components/theme-provider";
import { AuthProvider, useAuth } from "@/components/auth/auth-provider";
import type {
  GistSummary,
  Gist,
  GistScope,
  GistListFilters,
  TagSuggestion,
} from "@/types/gists";

type View = "list" | "detail" | "create" | "edit";

function GistsPageContent() {
  const { user, isLoading: authLoading } = useAuth();
  const [view, setView] = useState<View>("list");
  const [scope, setScope] = useState<GistScope>("my");
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [gists, setGists] = useState<GistSummary[]>([]);
  const [selectedGist, setSelectedGist] = useState<Gist | null>(null);
  const [editingGist, setEditingGist] = useState<Gist | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [totalCount, setTotalCount] = useState(0);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [popularTags, setPopularTags] = useState<TagSuggestion[]>([]);

  const fetchGists = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const filters: Partial<GistListFilters> = {
      scope,
      page,
      limit: 20,
      sort_by: "updated",
      sort_order: "desc",
    };

    if (selectedTags.length > 0) {
      filters.tags = selectedTags;
    }

    if (search) {
      filters.search = search;
    }

    const result = await listGists(filters);

    if (result.error) {
      setError(result.error);
      setGists([]);
    } else if (result.data) {
      setGists(result.data.gists);
      setTotalCount(result.data.total);
      setHasMore(result.data.has_more);
    }

    setIsLoading(false);
  }, [scope, selectedTags, search, page]);

  // Only fetch gists after auth is ready and user is logged in
  useEffect(() => {
    if (!authLoading && user) {
      fetchGists();
    }
  }, [authLoading, user, fetchGists]);

  const handleSelectGist = async (gist: GistSummary) => {
    setIsLoading(true);
    const result = await getGist(gist.id);
    if (result.data) {
      setSelectedGist(result.data);
      setView("detail");
    } else if (result.error) {
      setError(result.error);
    }
    setIsLoading(false);
  };

  const handleBackToList = () => {
    setSelectedGist(null);
    setEditingGist(null);
    setView("list");
  };

  const handleCreateNew = () => {
    setEditingGist(null);
    setView("create");
  };

  const handleEdit = (gist: Gist) => {
    setEditingGist(gist);
    setView("edit");
  };

  const handleDelete = async (gist: Gist) => {
    const result = await deleteGist(gist.id);
    if (result.error) {
      setError(result.error);
    } else {
      fetchGists();
      handleBackToList();
    }
  };

  const handleStar = async (gist: GistSummary | Gist) => {
    if (gist.is_starred) {
      await unstarGist(gist.id);
    } else {
      await starGist(gist.id);
    }
    fetchGists();
    if (selectedGist && selectedGist.id === gist.id) {
      const updated = await getGist(gist.id);
      if (updated.data) {
        setSelectedGist(updated.data);
      }
    }
  };

  const handleSaved = () => {
    fetchGists();
    handleBackToList();
  };

  const handleScopeChange = (newScope: GistScope) => {
    setScope(newScope);
    setPage(1);
  };

  const handleTagSelect = (tag: string) => {
    if (selectedTags.includes(tag)) {
      setSelectedTags(selectedTags.filter((t) => t !== tag));
    } else {
      setSelectedTags([...selectedTags, tag]);
    }
    setPage(1);
  };

  const handleSearchChange = (value: string) => {
    setSearch(value);
    setPage(1);
  };

  const renderContent = () => {
    // Show loading while auth is initializing
    if (authLoading) {
      return (
        <div className="h-full flex items-center justify-center text-muted-foreground">
          Loading...
        </div>
      );
    }

    // Show message if not authenticated
    if (!user) {
      return (
        <div className="h-full flex items-center justify-center text-muted-foreground">
          Please log in to view gists
        </div>
      );
    }

    switch (view) {
      case "detail":
        return selectedGist ? (
          <GistDetail
            gist={selectedGist}
            onBack={handleBackToList}
            onEdit={() => handleEdit(selectedGist)}
            onDelete={() => handleDelete(selectedGist)}
            onStar={() => handleStar(selectedGist)}
          />
        ) : null;

      case "create":
        return (
          <GistEditor
            onCancel={handleBackToList}
            onSaved={handleSaved}
          />
        );

      case "edit":
        return editingGist ? (
          <GistEditor
            gist={editingGist}
            onCancel={handleBackToList}
            onSaved={handleSaved}
          />
        ) : null;

      default:
        return (
          <GistList
            gists={gists}
            isLoading={isLoading}
            error={error}
            search={search}
            onSearchChange={handleSearchChange}
            onSelect={handleSelectGist}
            onStar={handleStar}
            onCreateNew={handleCreateNew}
            totalCount={totalCount}
            page={page}
            hasMore={hasMore}
            onPageChange={setPage}
          />
        );
    }
  };

  return (
    <div className="h-screen flex bg-background overflow-hidden">
        <GistSidebar
          scope={scope}
          onScopeChange={handleScopeChange}
          selectedTags={selectedTags}
          onTagSelect={handleTagSelect}
          popularTags={popularTags}
          onPopularTagsChange={setPopularTags}
        />

        <div className="flex-1 overflow-hidden">
          {renderContent()}
        </div>
    </div>
  );
}

export default function GistsPage() {
  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      themes={["light", "dark", "tokyo-night"]}
      disableTransitionOnChange
    >
      <AuthProvider>
        <GistsPageContent />
      </AuthProvider>
    </ThemeProvider>
  );
}
