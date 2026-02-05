"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Save, Loader2 } from "lucide-react";
import { GistCodeEditor } from "./gist-code-editor";
import { GistTagsInput } from "./gist-tags-input";
import { GistVisibilitySelector } from "./gist-visibility-selector";
import { createGist, updateGist } from "@/lib/gists-api";
import { LANGUAGE_LABELS } from "@/types/gists";
import type {
  Gist,
  GistCreate,
  GistUpdate,
  GistLanguage,
  GistVisibility,
} from "@/types/gists";

interface GistEditorProps {
  gist?: Gist;
  onCancel: () => void;
  onSaved: () => void;
}

export function GistEditor({ gist, onCancel, onSaved }: GistEditorProps) {
  const isEditing = !!gist;

  const [title, setTitle] = useState(gist?.title || "");
  const [description, setDescription] = useState(gist?.description || "");
  const [language, setLanguage] = useState<GistLanguage>(gist?.language || "sql");
  const [content, setContent] = useState(gist?.content || "");
  const [visibility, setVisibility] = useState<GistVisibility>(
    gist?.visibility || "private"
  );
  const [groupIds, setGroupIds] = useState<string[]>(
    gist?.groups.map((g) => g.group_id) || []
  );
  const [tags, setTags] = useState<string[]>(
    gist?.tags.map((t) => t.name) || []
  );
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSave = async () => {
    if (!title.trim()) {
      setError("Title is required");
      return;
    }

    if (!content.trim()) {
      setError("Content is required");
      return;
    }

    if (visibility === "group" && groupIds.length === 0) {
      setError("Select at least one group for group visibility");
      return;
    }

    setIsSaving(true);
    setError(null);

    try {
      if (isEditing) {
        const update: GistUpdate = {
          title,
          description: description || undefined,
          language,
          content,
          visibility,
          group_ids: visibility === "group" ? groupIds : undefined,
          tags,
        };

        const result = await updateGist(gist.id, update);
        if (result.error) {
          setError(result.error);
        } else {
          onSaved();
        }
      } else {
        const create: GistCreate = {
          title,
          description: description || undefined,
          language,
          content,
          visibility,
          group_ids: visibility === "group" ? groupIds : undefined,
          tags,
        };

        const result = await createGist(create);
        if (result.error) {
          setError(result.error);
        } else {
          onSaved();
        }
      }
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col h-full">
      {/* Top bar: Visibility + Title + Language + Cancel + Save */}
      <div className="flex items-center gap-3 px-4 py-3 border-b bg-muted/30">
        <GistVisibilitySelector
          visibility={visibility}
          onVisibilityChange={setVisibility}
          groupIds={groupIds}
          onGroupIdsChange={setGroupIds}
        />
        <Input
          id="title"
          placeholder="Gist title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className="flex-1 h-9 text-lg font-medium"
        />
        <Select
          value={language}
          onValueChange={(v) => setLanguage(v as GistLanguage)}
        >
          <SelectTrigger className="h-9 w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {Object.entries(LANGUAGE_LABELS).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button variant="outline" onClick={onCancel} disabled={isSaving}>
          Cancel
        </Button>
        <Button onClick={handleSave} disabled={isSaving}>
          {isSaving ? (
            <Loader2 className="h-4 w-4 mr-1 animate-spin" />
          ) : (
            <Save className="h-4 w-4 mr-1" />
          )}
          {isSaving ? "Saving..." : isEditing ? "Save" : "Create"}
        </Button>
      </div>

      {/* Main content */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left: Description and Tags */}
        <div className="w-64 border-r p-3 space-y-3 overflow-auto">
          <div className="space-y-1.5">
            <Label htmlFor="description" className="text-xs">Description</Label>
            <Textarea
              id="description"
              placeholder="Optional description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              className="text-sm"
            />
          </div>

          <GistTagsInput tags={tags} onTagsChange={setTags} />

          {error && (
            <div className="p-2 text-xs text-destructive bg-destructive/10 rounded">
              {error}
            </div>
          )}
        </div>

        {/* Right: Code editor */}
        <div className="flex-1 flex flex-col overflow-hidden">
          <GistCodeEditor
            value={content}
            language={language}
            onChange={setContent}
          />
        </div>
      </div>
    </div>
  );
}
