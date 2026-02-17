/**
 * @deprecated Use SaveQuerySheet instead (save-query-sheet.tsx).
 * This modal dialog has been replaced by a Sheet slide-over panel.
 * Kept for reference only.
 */
"use client";

import { useState, useEffect } from "react";
import { Bookmark, FolderPlus, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { GistVisibilitySelector } from "@/components/gists/gist-visibility-selector";
import { GistTagsInput } from "@/components/gists/gist-tags-input";
import type { Gist, GistCreate, GistUpdate, GistVisibility } from "@/types/gists";
import { FOLDER_TAG_PREFIX } from "@/types/gists";

interface SaveQueryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (data: GistCreate | GistUpdate, gistId?: string) => Promise<void>;
  currentSql: string;
  existingFolders: string[];
  editingGist?: Gist | null;
  isSaving?: boolean;
}

export function SaveQueryDialog({
  open,
  onOpenChange,
  onSave,
  currentSql,
  existingFolders,
  editingGist,
  isSaving = false,
}: SaveQueryDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [folder, setFolder] = useState("");
  const [newFolder, setNewFolder] = useState("");
  const [showNewFolder, setShowNewFolder] = useState(false);
  const [visibility, setVisibility] = useState<GistVisibility>("private");
  const [groupIds, setGroupIds] = useState<string[]>([]);
  const [tags, setTags] = useState<string[]>([]);

  // Reset form when dialog opens/closes or editing gist changes
  useEffect(() => {
    if (open) {
      if (editingGist) {
        setName(editingGist.title);
        setDescription(editingGist.description || "");
        setVisibility(editingGist.visibility);
        setGroupIds(editingGist.groups?.map((g) => g.group_id) || []);

        // Extract folder and non-folder tags
        const folderTag = editingGist.tags.find((t) =>
          t.name.startsWith(FOLDER_TAG_PREFIX)
        );
        const otherTags = editingGist.tags
          .filter((t) => !t.name.startsWith(FOLDER_TAG_PREFIX))
          .map((t) => t.name);

        if (folderTag) {
          // Convert folder tag back to readable name
          const folderName = folderTag.name
            .slice(FOLDER_TAG_PREFIX.length)
            .replace(/-/g, " ");
          // Capitalize first letter of each word
          setFolder(
            folderName
              .split(" ")
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(" ")
          );
        } else {
          setFolder("");
        }
        setTags(otherTags);
      } else {
        setName("");
        setDescription("");
        setFolder("");
        setVisibility("private");
        setGroupIds([]);
        setTags([]);
      }
      setNewFolder("");
      setShowNewFolder(false);
    }
  }, [open, editingGist]);

  async function handleSave() {
    if (!name.trim()) return;

    const finalFolder = showNewFolder ? newFolder.trim() : folder;

    // Convert folder to tag
    const folderTag = finalFolder
      ? `${FOLDER_TAG_PREFIX}${finalFolder.toLowerCase().replace(/\s+/g, "-")}`
      : null;

    // Combine folder tag with other tags (filter out any existing folder tags from user tags)
    const allTags = [
      ...(folderTag ? [folderTag] : []),
      ...tags.filter((t) => !t.startsWith(FOLDER_TAG_PREFIX)),
    ];

    if (editingGist) {
      // Update existing gist
      const update: GistUpdate = {
        title: name.trim(),
        description: description.trim() || undefined,
        visibility,
        group_ids: visibility === "group" ? groupIds : undefined,
        tags: allTags,
        change_reason: "Updated via query editor",
      };
      await onSave(update, editingGist.id);
    } else {
      // Create new gist
      const create: GistCreate = {
        title: name.trim(),
        description: description.trim() || undefined,
        language: "sql",
        content: currentSql,
        visibility,
        group_ids: visibility === "group" ? groupIds : undefined,
        tags: allTags,
      };
      await onSave(create);
    }
  }

  function generateNameFromSql(sql: string): string {
    // Try to extract a meaningful name from the SQL
    const singleLine = sql.replace(/\s+/g, " ").trim().toUpperCase();

    // Match common patterns
    if (singleLine.startsWith("SELECT")) {
      const fromMatch = singleLine.match(/FROM\s+(\w+)/i);
      if (fromMatch) {
        return `Query on ${fromMatch[1].toLowerCase()}`;
      }
    }

    return "Untitled Query";
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Bookmark className="h-5 w-5" />
            {editingGist ? "Edit Saved Query" : "Save Query"}
          </DialogTitle>
          <DialogDescription>
            {editingGist
              ? "Update the details of your saved query."
              : "Save this query for quick access later. You can share it with your team or keep it private."}
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 py-4">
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

          {/* Name */}
          <div className="grid gap-2">
            <Label htmlFor="name">Name</Label>
            <Input
              id="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={generateNameFromSql(currentSql)}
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
              placeholder="What does this query do?"
              rows={2}
            />
          </div>

          {/* Folder */}
          <div className="grid gap-2">
            <Label>Folder (optional)</Label>
            {showNewFolder ? (
              <div className="flex gap-2">
                <Input
                  value={newFolder}
                  onChange={(e) => setNewFolder(e.target.value)}
                  placeholder="New folder name"
                  className="flex-1"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setShowNewFolder(false);
                    setNewFolder("");
                  }}
                >
                  Cancel
                </Button>
              </div>
            ) : (
              <div className="flex gap-2">
                <Select value={folder || "__none__"} onValueChange={(v) => setFolder(v === "__none__" ? "" : v)}>
                  <SelectTrigger className="flex-1">
                    <SelectValue placeholder="Select folder..." />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">No folder</SelectItem>
                    {existingFolders.filter((f) => f && f.trim()).map((f) => (
                      <SelectItem key={f} value={f}>
                        {f}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  onClick={() => setShowNewFolder(true)}
                  title="Create new folder"
                  aria-label="Create new folder"
                >
                  <FolderPlus className="h-4 w-4" />
                </Button>
              </div>
            )}
          </div>

          {/* Tags */}
          <GistTagsInput
            tags={tags}
            onTagsChange={setTags}
            maxTags={9} // Leave room for folder tag
          />

          {/* SQL Preview */}
          <div className="grid gap-2">
            <Label>SQL</Label>
            <div className="bg-muted rounded-md p-2 font-mono text-xs max-h-24 overflow-auto">
              <pre className="whitespace-pre-wrap">
                {editingGist?.content || currentSql}
              </pre>
            </div>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isSaving}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!name.trim() || isSaving}>
            {isSaving ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                Saving...
              </>
            ) : editingGist ? (
              "Update"
            ) : (
              "Save"
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
