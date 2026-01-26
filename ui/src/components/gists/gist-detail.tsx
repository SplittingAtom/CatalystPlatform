"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  ArrowLeft,
  Star,
  Edit,
  Trash2,
  Copy,
  Clock,
  Eye,
  Lock,
  Users,
  Globe,
  History,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { GistCodeEditor } from "./gist-code-editor";
import { getGistVersions, restoreGistVersion } from "@/lib/gists-api";
import { LANGUAGE_LABELS, VISIBILITY_LABELS } from "@/types/gists";
import type { Gist, GistVersion, GistVisibility } from "@/types/gists";

interface GistDetailProps {
  gist: Gist;
  onBack: () => void;
  onEdit: () => void;
  onDelete: () => void;
  onStar: () => void;
}

const VISIBILITY_ICONS: Record<GistVisibility, React.ReactNode> = {
  private: <Lock className="h-4 w-4" />,
  group: <Users className="h-4 w-4" />,
  public: <Globe className="h-4 w-4" />,
};

function formatDate(dateString: string): string {
  return new Date(dateString).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function GistDetail({
  gist,
  onBack,
  onEdit,
  onDelete,
  onStar,
}: GistDetailProps) {
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [versions, setVersions] = useState<GistVersion[]>([]);
  const [isLoadingVersions, setIsLoadingVersions] = useState(false);

  const handleCopy = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(gist.content);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = gist.content;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }
    } catch (err) {
      console.error("Failed to copy:", err);
    }
  };

  const handleShowHistory = async () => {
    if (!showHistory) {
      setIsLoadingVersions(true);
      const result = await getGistVersions(gist.id);
      if (result.data) {
        setVersions(result.data);
      }
      setIsLoadingVersions(false);
    }
    setShowHistory(!showHistory);
  };

  const handleRestoreVersion = async (version: number) => {
    await restoreGistVersion(gist.id, version);
    // Refresh will happen when dialog closes
  };

  return (
    <div className="flex flex-col h-full">
      <div className="p-4 border-b">
        {/* Header row: Back + Title + Actions */}
        <div className="flex items-center gap-3 mb-3">
          <Button variant="ghost" size="sm" onClick={onBack} className="shrink-0">
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <h2 className="text-xl font-semibold truncate flex-1">{gist.title}</h2>
          <div className="flex items-center gap-2 shrink-0">
            <Button
              variant="ghost"
              size="sm"
              className={cn(gist.is_starred && "text-yellow-500")}
              onClick={onStar}
            >
              <Star
                className={cn("h-4 w-4", gist.is_starred && "fill-current")}
              />
              {gist.star_count > 0 && (
                <span className="ml-1">{gist.star_count}</span>
              )}
            </Button>
            <Button variant="outline" size="sm" onClick={handleShowHistory}>
              <History className="h-4 w-4 mr-1" />
              History
            </Button>
            <Button variant="outline" size="sm" onClick={onEdit}>
              <Edit className="h-4 w-4 mr-1" />
              Edit
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="text-destructive"
              onClick={() => setShowDeleteDialog(true)}
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Metadata */}
        <div className="flex items-center gap-3 text-sm text-muted-foreground">
          <span className="flex items-center gap-1">
            {VISIBILITY_ICONS[gist.visibility]}
            {VISIBILITY_LABELS[gist.visibility]}
          </span>
          <span className="flex items-center gap-1">
            <Clock className="h-4 w-4" />
            Updated {formatDate(gist.updated_at)}
          </span>
          <span className="flex items-center gap-1">
            <Eye className="h-4 w-4" />
            {gist.view_count} views
          </span>
          <span>Version {gist.version}</span>
        </div>

        {gist.description && (
          <p className="text-sm text-muted-foreground mt-2">
            {gist.description}
          </p>
        )}

        {gist.tags.length > 0 && (
          <div className="flex flex-wrap gap-1 mt-2">
            {gist.tags.map((tag) => (
              <Badge key={tag.id} variant="secondary" className="text-xs">
                {tag.name}
              </Badge>
            ))}
          </div>
        )}

        {gist.visibility === "group" && gist.groups.length > 0 && (
          <div className="flex items-center gap-1 mt-2 text-xs text-muted-foreground">
            <Users className="h-3 w-3" />
            Shared with:{" "}
            {gist.groups.map((g) => g.group_name).join(", ")}
          </div>
        )}
      </div>

      <div className="flex-1 overflow-hidden flex flex-col">
        {showHistory ? (
          <ScrollArea className="h-full">
            <div className="p-4 space-y-2">
              <h3 className="font-medium mb-3">Version History</h3>
              {isLoadingVersions ? (
                <p className="text-sm text-muted-foreground">Loading...</p>
              ) : (
                versions.map((v) => (
                  <div
                    key={v.id}
                    className="p-3 border rounded-lg flex items-center justify-between"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-medium">v{v.version}</span>
                        <Badge variant="outline" className="text-xs">
                          {v.change_type}
                        </Badge>
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {formatDate(v.changed_at)}
                        {v.changed_by_name && ` by ${v.changed_by_name}`}
                      </p>
                      {v.change_reason && (
                        <p className="text-xs text-muted-foreground mt-1">
                          {v.change_reason}
                        </p>
                      )}
                    </div>
                    {v.version !== gist.version && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleRestoreVersion(v.version)}
                      >
                        Restore
                      </Button>
                    )}
                  </div>
                ))
              )}
            </div>
          </ScrollArea>
        ) : (
          <div className="h-full flex flex-col">
            <div className="flex items-center justify-between px-4 py-2 border-b bg-muted/30">
              <Badge variant="outline" className="text-xs">
                {LANGUAGE_LABELS[gist.language]}
              </Badge>
              <Button variant="ghost" size="sm" onClick={handleCopy}>
                <Copy className="h-4 w-4 mr-1" />
                Copy
              </Button>
            </div>
            <div className="flex-1 overflow-hidden">
              <GistCodeEditor
                value={gist.content}
                language={gist.language}
                readOnly
              />
            </div>
          </div>
        )}
      </div>

      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Gist</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete "{gist.title}"? This action cannot
              be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground"
              onClick={onDelete}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
