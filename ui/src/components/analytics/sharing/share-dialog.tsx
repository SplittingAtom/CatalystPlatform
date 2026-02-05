"use client";

import { useState, useEffect } from "react";
import {
  Copy,
  Check,
  Link,
  Lock,
  Trash2,
  Loader2,
  Calendar,
  Eye,
  Users,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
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
import { Badge } from "@/components/ui/badge";
import {
  createShareLink,
  listDashboardShareLinks,
  deleteShareLink,
} from "@/lib/analytics-api";
import type { ShareLink, ShareAccessType } from "@/types/analytics";

interface ShareDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dashboardId: string;
  dashboardName: string;
  chartId?: string;
  chartName?: string;
}

export function ShareDialog({
  open,
  onOpenChange,
  dashboardId,
  dashboardName,
  chartId,
  chartName,
}: ShareDialogProps) {
  const [isLoading, setIsLoading] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [shareLinks, setShareLinks] = useState<ShareLink[]>([]);
  const [error, setError] = useState<string | null>(null);

  // New link form state
  const [accessType, setAccessType] = useState<ShareAccessType>("view");
  const [usePassword, setUsePassword] = useState(false);
  const [password, setPassword] = useState("");
  const [useExpiration, setUseExpiration] = useState(false);
  const [expirationDays, setExpirationDays] = useState("7");

  // Copy state
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const title = chartId ? chartName || "Chart" : dashboardName;
  const shareTarget = chartId ? "chart" : "dashboard";

  // Load existing share links
  useEffect(() => {
    if (open && dashboardId) {
      loadShareLinks();
    }
  }, [open, dashboardId]);

  const loadShareLinks = async () => {
    setIsLoading(true);
    setError(null);

    const result = await listDashboardShareLinks(dashboardId);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setShareLinks(result.data);
    }

    setIsLoading(false);
  };

  const handleCreateLink = async () => {
    setIsCreating(true);
    setError(null);

    let expiresAt: string | undefined;
    if (useExpiration) {
      const date = new Date();
      date.setDate(date.getDate() + parseInt(expirationDays));
      expiresAt = date.toISOString();
    }

    const result = await createShareLink({
      dashboard_id: chartId ? undefined : dashboardId,
      chart_id: chartId,
      access_type: accessType,
      password: usePassword ? password : undefined,
      expires_at: expiresAt,
    });

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setShareLinks((prev) => [result.data!, ...prev]);
      // Reset form
      setPassword("");
      setUsePassword(false);
    }

    setIsCreating(false);
  };

  const handleDeleteLink = async (linkId: string) => {
    const result = await deleteShareLink(linkId);
    if (result.error) {
      setError(result.error);
    } else {
      setShareLinks((prev) => prev.filter((l) => l.id !== linkId));
    }
  };

  const copyToClipboard = async (link: ShareLink) => {
    try {
      await navigator.clipboard.writeText(link.url);
      setCopiedId(link.id);
      setTimeout(() => setCopiedId(null), 2000);
    } catch (err) {
      console.error("Failed to copy:", err);
    }
  };

  const formatDate = (dateStr: string | null) => {
    if (!dateStr) return "Never";
    return new Date(dateStr).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Share {title}</DialogTitle>
          <DialogDescription>
            Create a share link to let others view this {shareTarget}.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <div className="bg-destructive/10 text-destructive text-sm p-3 rounded-md">
            {error}
          </div>
        )}

        {/* Create New Link Section */}
        <div className="space-y-4 border rounded-lg p-4">
          <h4 className="font-medium">Create New Link</h4>

          <div className="grid gap-4">
            {/* Access Type */}
            <div className="flex items-center gap-4">
              <Label className="w-24">Access</Label>
              <Select
                value={accessType}
                onValueChange={(v) => setAccessType(v as ShareAccessType)}
              >
                <SelectTrigger className="w-40">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="view">
                    <div className="flex items-center gap-2">
                      <Eye className="h-4 w-4" />
                      View Only
                    </div>
                  </SelectItem>
                  <SelectItem value="interact">
                    <div className="flex items-center gap-2">
                      <Users className="h-4 w-4" />
                      Interactive
                    </div>
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>

            {/* Password Protection */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Lock className="h-4 w-4 text-muted-foreground" />
                <Label>Password Protection</Label>
              </div>
              <Switch
                checked={usePassword}
                onCheckedChange={setUsePassword}
              />
            </div>

            {usePassword && (
              <div className="flex items-center gap-4">
                <Label className="w-24">Password</Label>
                <Input
                  type="password"
                  placeholder="Enter password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="flex-1"
                />
              </div>
            )}

            {/* Expiration */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Calendar className="h-4 w-4 text-muted-foreground" />
                <Label>Set Expiration</Label>
              </div>
              <Switch
                checked={useExpiration}
                onCheckedChange={setUseExpiration}
              />
            </div>

            {useExpiration && (
              <div className="flex items-center gap-4">
                <Label className="w-24">Expires in</Label>
                <Select value={expirationDays} onValueChange={setExpirationDays}>
                  <SelectTrigger className="w-40">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="1">1 day</SelectItem>
                    <SelectItem value="7">7 days</SelectItem>
                    <SelectItem value="30">30 days</SelectItem>
                    <SelectItem value="90">90 days</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            )}
          </div>

          <Button
            onClick={handleCreateLink}
            disabled={isCreating || (usePassword && !password)}
            className="w-full"
          >
            {isCreating ? (
              <>
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                Creating...
              </>
            ) : (
              <>
                <Link className="h-4 w-4 mr-2" />
                Create Share Link
              </>
            )}
          </Button>
        </div>

        {/* Existing Links Section */}
        <div className="space-y-2">
          <h4 className="font-medium">Existing Links</h4>

          {isLoading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : shareLinks.length === 0 ? (
            <div className="text-center py-8 text-muted-foreground">
              No share links yet
            </div>
          ) : (
            <div className="overflow-x-auto border rounded-lg overflow-hidden">
              <Table className="min-w-[600px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Link</TableHead>
                    <TableHead>Access</TableHead>
                    <TableHead>Expires</TableHead>
                    <TableHead className="text-right">Views</TableHead>
                    <TableHead></TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shareLinks.map((link) => (
                    <TableRow key={link.id}>
                      <TableCell className="font-mono text-sm">
                        <div className="flex items-center gap-2">
                          {link.has_password && (
                            <Lock className="h-3 w-3 text-muted-foreground" />
                          )}
                          <span className="truncate max-w-[200px]">
                            {link.url}
                          </span>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-6 w-6"
                            onClick={() => copyToClipboard(link)}
                            aria-label="Copy link"
                          >
                            {copiedId === link.id ? (
                              <Check className="h-3 w-3 text-green-500" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                          </Button>
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">{link.access_type}</Badge>
                      </TableCell>
                      <TableCell className="text-muted-foreground text-sm">
                        {formatDate(link.expires_at)}
                      </TableCell>
                      <TableCell className="text-right">
                        {link.view_count}
                      </TableCell>
                      <TableCell>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-6 w-6 text-destructive"
                          onClick={() => handleDeleteLink(link.id)}
                          aria-label="Delete share link"
                        >
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
