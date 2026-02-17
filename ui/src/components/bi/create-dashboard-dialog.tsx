/**
 * @deprecated Use InlineCreateDashboardCard instead (inline-create-dashboard-card.tsx).
 * This modal dialog has been replaced by an inline form card in the dashboard grid.
 * Kept for reference only.
 */
"use client";

import { useState, useEffect } from "react";
import { Loader2 } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { createDashboard, listTemplates } from "@/lib/bi-api";
import type { Template } from "@/types/bi";

interface CreateDashboardDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (dashboardId: string) => void;
}

export function CreateDashboardDialog({
  open,
  onOpenChange,
  onCreated,
}: CreateDashboardDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingTemplates, setIsLoadingTemplates] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Load templates
  useEffect(() => {
    if (open) {
      setIsLoadingTemplates(true);
      listTemplates().then((result) => {
        if (result.data) {
          setTemplates(result.data.templates);
        }
        setIsLoadingTemplates(false);
      });
    }
  }, [open]);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setName("");
      setDescription("");
      setTemplateId(null);
      setError(null);
    }
  }, [open]);

  const handleCreate = async () => {
    if (!name.trim()) {
      setError("Dashboard name is required");
      return;
    }

    setIsLoading(true);
    setError(null);

    const result = await createDashboard({
      name: name.trim(),
      description: description.trim() || undefined,
      template_id: templateId || undefined,
    });

    setIsLoading(false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      onCreated(result.data.id);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[425px]">
        <DialogHeader>
          <DialogTitle>Create New Dashboard</DialogTitle>
          <DialogDescription>
            Create a new dashboard to visualize your data. You can optionally start from a
            template.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <div className="grid gap-2">
            <Label htmlFor="name">Name</Label>
            <Input
              id="name"
              placeholder="My Dashboard"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleCreate()}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              placeholder="Dashboard description..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="template">Template (optional)</Label>
            <Select
              value={templateId || "none"}
              onValueChange={(value) => setTemplateId(value === "none" ? null : value)}
            >
              <SelectTrigger id="template">
                <SelectValue placeholder="Start from scratch" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">Start from scratch</SelectItem>
                {isLoadingTemplates ? (
                  <SelectItem value="loading" disabled>
                    Loading templates...
                  </SelectItem>
                ) : (
                  templates.map((template) => (
                    <SelectItem key={template.id} value={template.id}>
                      {template.name}
                    </SelectItem>
                  ))
                )}
              </SelectContent>
            </Select>
            {templateId && templates.find((t) => t.id === templateId)?.description && (
              <p className="text-sm text-muted-foreground">
                {templates.find((t) => t.id === templateId)?.description}
              </p>
            )}
          </div>

          {error && <p className="text-sm text-destructive">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleCreate} disabled={isLoading || !name.trim()}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Create Dashboard
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
