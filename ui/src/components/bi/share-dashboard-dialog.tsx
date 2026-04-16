"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import {
  Copy,
  Check,
  Lock,
  Trash2,
  Eye,
  MousePointerClick,
  Code,
  Loader2,
  Plus,
  Link,
  Calendar,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
import { Separator } from "@/components/ui/separator";
import { toast } from "sonner";
import {
  createShareLink,
  listDashboardShareLinks,
  deleteShareLink,
} from "@/lib/api/analytics";
import type { ShareLink, ShareAccessType } from "@/types/analytics";

interface ShareDashboardDialogProps {
  dashboardId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const ACCESS_TYPE_CONFIG: Record<
  ShareAccessType,
  { label: string; icon: typeof Eye; description: string }
> = {
  view: {
    label: "View",
    icon: Eye,
    description: "Read-only access",
  },
  interact: {
    label: "Interact",
    icon: MousePointerClick,
    description: "Can use filters and drill-down",
  },
  embed: {
    label: "Embed",
    icon: Code,
    description: "Embeddable in external pages",
  },
};

function getShareUrl(token: string): string {
  if (typeof window !== "undefined") {
    return `${window.location.origin}/share/${token}`;
  }
  return `/share/${token}`;
}

function formatExpiration(expiresAt: string | null): string {
  if (!expiresAt) return "No expiration";
  const date = new Date(expiresAt);
  const now = new Date();
  if (date < now) return "Expired";
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function ShareDashboardDialog({
  dashboardId,
  open,
  onOpenChange,
}: ShareDashboardDialogProps) {
  const [links, setLinks] = useState<ShareLink[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [deletingLinkId, setDeletingLinkId] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  // Create form state
  const [accessType, setAccessType] = useState<ShareAccessType>("view");
  const [password, setPassword] = useState("");
  const [usePassword, setUsePassword] = useState(false);
  const [expiresAt, setExpiresAt] = useState("");

  const loadLinks = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    const result = await listDashboardShareLinks(dashboardId);
    if (result.data) {
      setLinks(result.data);
    } else {
      setLoadError(result.error ?? "Failed to load share links");
    }
    setIsLoading(false);
  }, [dashboardId]);

  useEffect(() => {
    if (open) {
      loadLinks();
    }
  }, [open, loadLinks]);

  const handleCreate = async () => {
    if (expiresAt) {
      const expiry = new Date(expiresAt);
      if (expiry <= new Date()) {
        toast.error("Expiration date must be in the future");
        return;
      }
    }

    setIsCreating(true);
    try {
      const result = await createShareLink({
        dashboard_id: dashboardId,
        access_type: accessType,
        password: usePassword && password ? password : undefined,
        expires_at: expiresAt || undefined,
      });

      if (result.data) {
        toast.success("Share link created");
        setLinks((prev) => [result.data!, ...prev]);
        // Reset form
        setAccessType("view");
        setPassword("");
        setUsePassword(false);
        setExpiresAt("");
      } else {
        toast.error("Failed to create share link", {
          description: result.error,
        });
      }
    } finally {
      setIsCreating(false);
    }
  };

  const handleDelete = async (linkId: string) => {
    try {
      const result = await deleteShareLink(linkId);
      if (result.data) {
        toast.success("Share link deleted");
        setLinks((prev) => prev.filter((l) => l.id !== linkId));
      } else {
        toast.error("Failed to delete share link", {
          description: result.error,
        });
      }
    } finally {
      setDeletingLinkId(null);
    }
  };

  const handleCopy = async (link: ShareLink) => {
    const url = getShareUrl(link.token);
    let copied = false;

    // Try modern clipboard API first
    if (navigator.clipboard) {
      try {
        await navigator.clipboard.writeText(url);
        copied = true;
      } catch {
        // Falls through to execCommand fallback
      }
    }

    // Fallback: create textarea inside dialog portal so focus trap doesn't block it
    if (!copied) {
      try {
        const container = dialogRef.current ?? document.body;
        const textarea = document.createElement("textarea");
        textarea.value = url;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        textarea.style.opacity = "0";
        container.appendChild(textarea);
        textarea.focus();
        textarea.select();
        copied = document.execCommand("copy");
        container.removeChild(textarea);
      } catch {
        // ignore
      }
    }

    if (copied) {
      setCopiedId(link.id);
      toast.success("Link copied to clipboard");
      setTimeout(() => setCopiedId(null), 2000);
    } else {
      toast.error("Could not copy to clipboard");
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent ref={dialogRef} className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Link className="h-4 w-4" />
              Share Dashboard
            </DialogTitle>
            <DialogDescription>
              Create shareable links for this dashboard. Anyone with the link can
              access it.
            </DialogDescription>
          </DialogHeader>

          {/* Create new link */}
          <div className="space-y-3">
            <Label className="text-sm font-medium">New share link</Label>

            <div className="flex items-center gap-2">
              <Select
                value={accessType}
                onValueChange={(v) => setAccessType(v as ShareAccessType)}
              >
                <SelectTrigger className="w-[140px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {Object.entries(ACCESS_TYPE_CONFIG).map(([key, config]) => (
                    <SelectItem key={key} value={key}>
                      <span className="flex items-center gap-2">
                        <config.icon className="h-3.5 w-3.5" />
                        {config.label}
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <Button onClick={handleCreate} disabled={isCreating} size="sm">
                {isCreating ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Plus className="h-4 w-4" />
                )}
                Create Link
              </Button>
            </div>

            {/* Optional settings row */}
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2">
                <input
                  type="checkbox"
                  id="use-password"
                  checked={usePassword}
                  onChange={(e) => {
                    setUsePassword(e.target.checked);
                    if (!e.target.checked) setPassword("");
                  }}
                  className="rounded border-input"
                />
                <Label htmlFor="use-password" className="text-sm">
                  Password
                </Label>
                {usePassword && (
                  <Input
                    type="password"
                    placeholder="Set password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="h-8 w-36"
                  />
                )}
              </div>

              <div className="flex items-center gap-2">
                <Calendar className="h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  type="date"
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                  className="h-8 w-40"
                  min={new Date().toISOString().split("T")[0]}
                  placeholder="No expiration"
                />
              </div>
            </div>
          </div>

          <Separator />

          {/* Existing links */}
          <div className="space-y-2">
            <Label className="text-sm font-medium">
              Active links{" "}
              {links.length > 0 && (
                <span className="text-muted-foreground">({links.length})</span>
              )}
            </Label>

            {isLoading ? (
              <div className="flex items-center justify-center py-6">
                <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
              </div>
            ) : loadError ? (
              <p className="text-sm text-destructive py-4 text-center">
                {loadError}
              </p>
            ) : links.length === 0 ? (
              <p className="text-sm text-muted-foreground py-4 text-center">
                No share links yet. Create one above.
              </p>
            ) : (
              <div className="space-y-2 max-h-64 overflow-y-auto">
                {links.map((link) => {
                  const config = ACCESS_TYPE_CONFIG[link.access_type];
                  const Icon = config.icon;

                  return (
                    <div
                      key={link.id}
                      className="flex items-center gap-2 p-2 rounded-md border bg-muted/50"
                    >
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-1.5">
                          <Badge variant="secondary" className="text-xs">
                            <Icon className="h-3 w-3 mr-1" />
                            {config.label}
                          </Badge>
                          {link.has_password && (
                            <Lock className="h-3 w-3 text-muted-foreground" />
                          )}
                          <span className="text-xs text-muted-foreground">
                            {formatExpiration(link.expires_at)}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 mt-1">
                          <code className="text-xs text-muted-foreground truncate">
                            /share/{link.token.slice(0, 12)}...
                          </code>
                          <span className="text-xs text-muted-foreground">
                            {link.view_count} view
                            {link.view_count !== 1 ? "s" : ""}
                          </span>
                        </div>
                      </div>

                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 flex-shrink-0"
                        aria-label="Copy share link"
                        onClick={() => handleCopy(link)}
                      >
                        {copiedId === link.id ? (
                          <Check className="h-3.5 w-3.5 text-green-500" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>

                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 flex-shrink-0 text-destructive hover:text-destructive"
                        aria-label="Delete share link"
                        onClick={() => setDeletingLinkId(link.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Delete confirmation */}
      <AlertDialog
        open={!!deletingLinkId}
        onOpenChange={(open) => !open && setDeletingLinkId(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Share Link</AlertDialogTitle>
            <AlertDialogDescription>
              Anyone with this link will no longer be able to access the
              dashboard. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() => deletingLinkId && handleDelete(deletingLinkId)}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
