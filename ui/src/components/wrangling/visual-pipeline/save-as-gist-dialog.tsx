"use client";

/**
 * Save as Gist Dialog
 * Saves wrangling pipeline code as a Python gist
 */

import { useState, useEffect } from "react";
import { FileCode, Loader2, AlertCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { GistVisibilitySelector } from "@/components/gists/gist-visibility-selector";
import { GistTagsInput } from "@/components/gists/gist-tags-input";
import { createGist } from "@/lib/gists-api";
import type { GistCreate, GistVisibility } from "@/types/gists";
import type { WranglingEngine } from "./types";

interface SaveAsGistDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  code: string;
  sourceTable: string;
  engine: WranglingEngine;
  operationCount: number;
}

export function SaveAsGistDialog({
  open,
  onOpenChange,
  code,
  sourceTable,
  engine,
  operationCount,
}: SaveAsGistDialogProps) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<GistVisibility>("private");
  const [groupIds, setGroupIds] = useState<string[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      // Generate title from source table
      const tableParts = sourceTable.split(".");
      const tableName = tableParts[tableParts.length - 1] || "transform";
      setTitle(`Transform ${tableName}`);
      setDescription("");
      setVisibility("private");
      setGroupIds([]);
      // Auto-add relevant tags
      setTags(["wrangling", "generated", engine]);
      setError(null);
      setSuccess(false);
    }
  }, [open, sourceTable, engine]);

  async function handleSave() {
    if (!title.trim() || !code) return;

    setIsSaving(true);
    setError(null);

    try {
      const gist: GistCreate = {
        title: title.trim(),
        description: description.trim() || `Generated from wrangling pipeline on ${sourceTable} (${operationCount} operations)`,
        language: "python",
        content: code,
        visibility,
        group_ids: visibility === "group" ? groupIds : undefined,
        tags,
      };

      const result = await createGist(gist);

      if (result.error) {
        setError(result.error);
        return;
      }

      setSuccess(true);
      // Close dialog after brief delay to show success
      setTimeout(() => {
        onOpenChange(false);
      }, 1000);
    } catch (err) {
      setError(String(err));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[85vh]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileCode className="h-5 w-5" />
            Save as Gist
          </DialogTitle>
          <DialogDescription>
            Save this wrangling pipeline as a reusable Python function gist.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          {/* Success message */}
          {success && (
            <Alert className="border-green-500 bg-green-500/10">
              <AlertDescription className="text-green-600 dark:text-green-400">
                Gist saved successfully! You can find it in the Gists section.
              </AlertDescription>
            </Alert>
          )}

          {/* Error message */}
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {/* Visibility */}
          <div className="grid gap-2">
            <Label>Visibility</Label>
            <GistVisibilitySelector
              visibility={visibility}
              onVisibilityChange={setVisibility}
              groupIds={groupIds}
              onGroupIdsChange={setGroupIds}
            />
          </div>

          {/* Title */}
          <div className="grid gap-2">
            <Label htmlFor="title">Title</Label>
            <Input
              id="title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Enter a title for this gist"
              autoFocus
            />
          </div>

          {/* Description */}
          <div className="grid gap-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What does this transformation do?"
              rows={2}
            />
          </div>

          {/* Tags */}
          <GistTagsInput
            tags={tags}
            onTagsChange={setTags}
            maxTags={10}
          />

          {/* Code Preview */}
          <div className="grid gap-2">
            <Label>Generated Code</Label>
            <ScrollArea className="h-[180px] rounded-md border">
              <pre className="p-3 text-xs font-mono whitespace-pre-wrap">
                {code}
              </pre>
            </ScrollArea>
            <p className="text-xs text-muted-foreground">
              {engine === "pandas" ? "Pandas" : "Polars"} function with {operationCount} operation{operationCount !== 1 ? "s" : ""}
            </p>
          </div>
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={isSaving}
          >
            {success ? "Close" : "Cancel"}
          </Button>
          {!success && (
            <Button onClick={handleSave} disabled={!title.trim() || !code || isSaving}>
              {isSaving ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  Saving...
                </>
              ) : (
                "Save Gist"
              )}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
