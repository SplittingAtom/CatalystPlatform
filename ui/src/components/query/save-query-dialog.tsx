"use client";

import { useState, useEffect } from "react";
import { Bookmark, FolderPlus } from "lucide-react";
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
import type { SavedQuery } from "./saved-queries";

interface SaveQueryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (query: Omit<SavedQuery, "id" | "createdAt" | "updatedAt">) => void;
  currentSql: string;
  existingFolders: string[];
  editingQuery?: SavedQuery | null;
}

export function SaveQueryDialog({
  open,
  onOpenChange,
  onSave,
  currentSql,
  existingFolders,
  editingQuery,
}: SaveQueryDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [folder, setFolder] = useState("");
  const [newFolder, setNewFolder] = useState("");
  const [showNewFolder, setShowNewFolder] = useState(false);

  // Reset form when dialog opens/closes or editing query changes
  useEffect(() => {
    if (open) {
      if (editingQuery) {
        setName(editingQuery.name);
        setDescription(editingQuery.description || "");
        setFolder(editingQuery.folder || "");
      } else {
        setName("");
        setDescription("");
        setFolder("");
      }
      setNewFolder("");
      setShowNewFolder(false);
    }
  }, [open, editingQuery]);

  function handleSave() {
    if (!name.trim()) return;

    const finalFolder = showNewFolder ? newFolder.trim() : folder;

    onSave({
      name: name.trim(),
      description: description.trim() || undefined,
      sql: editingQuery?.sql || currentSql,
      folder: finalFolder || undefined,
    });

    // Reset form
    setName("");
    setDescription("");
    setFolder("");
    setNewFolder("");
    setShowNewFolder(false);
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
      <DialogContent className="sm:max-w-[425px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Bookmark className="h-5 w-5" />
            {editingQuery ? "Edit Saved Query" : "Save Query"}
          </DialogTitle>
          <DialogDescription>
            {editingQuery
              ? "Update the details of your saved query."
              : "Save this query for quick access later."}
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 py-4">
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
                <Select value={folder} onValueChange={setFolder}>
                  <SelectTrigger className="flex-1">
                    <SelectValue placeholder="Select folder..." />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="">No folder</SelectItem>
                    {existingFolders.map((f) => (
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
                >
                  <FolderPlus className="h-4 w-4" />
                </Button>
              </div>
            )}
          </div>

          {/* SQL Preview */}
          <div className="grid gap-2">
            <Label>SQL</Label>
            <div className="bg-muted rounded-md p-2 font-mono text-xs max-h-24 overflow-auto">
              <pre className="whitespace-pre-wrap">
                {editingQuery?.sql || currentSql}
              </pre>
            </div>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!name.trim()}>
            {editingQuery ? "Update" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
