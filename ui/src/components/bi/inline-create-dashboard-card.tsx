"use client";

import { useState, useEffect, useRef } from "react";
import { Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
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
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { createDashboard, listTemplates } from "@/lib/bi-api";
import type { Template } from "@/types/bi";

interface InlineCreateDashboardCardProps {
  onCreated: (dashboardId: string) => void;
  onCancel: () => void;
}

export function InlineCreateDashboardCard({
  onCreated,
  onCancel,
}: InlineCreateDashboardCardProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingTemplates, setIsLoadingTemplates] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const nameInputRef = useRef<HTMLInputElement>(null);

  // Load templates on mount
  useEffect(() => {
    listTemplates()
      .then((result) => {
        if (result.data) {
          setTemplates(result.data.templates);
        }
      })
      .catch(() => {
        // Templates are optional - continue without them
      })
      .finally(() => {
        setIsLoadingTemplates(false);
      });
  }, []);

  // Auto-focus name field
  useEffect(() => {
    nameInputRef.current?.focus();
  }, []);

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

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && name.trim() && !isLoading) {
      e.preventDefault();
      handleCreate();
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
    }
  };

  return (
    <Card
      className="ring-2 ring-primary/20 relative"
      onKeyDown={handleKeyDown}
    >
      <Button
        variant="ghost"
        size="sm"
        className="absolute top-2 right-2 h-6 w-6 p-0"
        onClick={onCancel}
        disabled={isLoading}
        aria-label="Cancel creating dashboard"
      >
        <X className="h-4 w-4" />
      </Button>

      <CardHeader className="pb-3">
        <CardTitle className="text-sm">New Dashboard</CardTitle>
      </CardHeader>

      <CardContent className="space-y-3 pb-3">
        {/* Name */}
        <div className="space-y-1.5">
          <Label htmlFor="inline-dash-name" className="text-xs">
            Name
          </Label>
          <Input
            ref={nameInputRef}
            id="inline-dash-name"
            placeholder="My Dashboard"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="h-8 text-sm"
          />
        </div>

        {/* Description */}
        <div className="space-y-1.5">
          <Label htmlFor="inline-dash-desc" className="text-xs">
            Description (optional)
          </Label>
          <Textarea
            id="inline-dash-desc"
            placeholder="Dashboard description..."
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={2}
            className="text-sm resize-none"
          />
        </div>

        {/* Template */}
        <div className="space-y-1.5">
          <Label className="text-xs">Template (optional)</Label>
          <Select
            value={templateId || "none"}
            onValueChange={(value) =>
              setTemplateId(value === "none" ? null : value)
            }
          >
            <SelectTrigger className="h-8 text-xs">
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
        </div>

        {error && <p className="text-xs text-destructive">{error}</p>}
      </CardContent>

      <CardFooter className="pt-0">
        <Button
          size="sm"
          className="w-full h-8 text-xs"
          onClick={handleCreate}
          disabled={isLoading || !name.trim()}
        >
          {isLoading && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
          Create Dashboard
        </Button>
      </CardFooter>
    </Card>
  );
}
