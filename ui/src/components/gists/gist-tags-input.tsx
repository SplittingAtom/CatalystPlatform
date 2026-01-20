"use client";

import { useState, useEffect, useRef } from "react";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { X } from "lucide-react";
import { getTagSuggestions } from "@/lib/gists-api";
import type { TagSuggestion } from "@/types/gists";

interface GistTagsInputProps {
  tags: string[];
  onTagsChange: (tags: string[]) => void;
  maxTags?: number;
}

export function GistTagsInput({
  tags,
  onTagsChange,
  maxTags = 10,
}: GistTagsInputProps) {
  const [input, setInput] = useState("");
  const [suggestions, setSuggestions] = useState<TagSuggestion[]>([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const fetchSuggestions = async () => {
      if (input.length >= 1) {
        const result = await getTagSuggestions(input, 5);
        if (result.data) {
          setSuggestions(result.data.filter((s) => !tags.includes(s.name)));
        }
      } else {
        setSuggestions([]);
      }
    };

    const timer = setTimeout(fetchSuggestions, 200);
    return () => clearTimeout(timer);
  }, [input, tags]);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setShowSuggestions(false);
      }
    };

    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const addTag = (tag: string) => {
    const normalizedTag = tag.toLowerCase().trim().replace(/[^a-z0-9-]/g, "-");
    if (
      normalizedTag &&
      !tags.includes(normalizedTag) &&
      tags.length < maxTags
    ) {
      onTagsChange([...tags, normalizedTag]);
    }
    setInput("");
    setShowSuggestions(false);
  };

  const removeTag = (tag: string) => {
    onTagsChange(tags.filter((t) => t !== tag));
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && input) {
      e.preventDefault();
      addTag(input);
    } else if (e.key === "Backspace" && !input && tags.length > 0) {
      removeTag(tags[tags.length - 1]);
    } else if (e.key === "Escape") {
      setShowSuggestions(false);
    }
  };

  return (
    <div className="space-y-2" ref={containerRef}>
      <Label>Tags</Label>
      <div className="relative">
        <div className="flex flex-wrap gap-1 p-2 border rounded-md bg-background min-h-10">
          {tags.map((tag) => (
            <Badge key={tag} variant="secondary" className="gap-1">
              {tag}
              <button
                type="button"
                onClick={() => removeTag(tag)}
                className="ml-1 hover:text-destructive"
              >
                <X className="h-3 w-3" />
              </button>
            </Badge>
          ))}
          {tags.length < maxTags && (
            <Input
              ref={inputRef}
              type="text"
              placeholder={tags.length === 0 ? "Add tags..." : ""}
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                setShowSuggestions(true);
              }}
              onFocus={() => setShowSuggestions(true)}
              onKeyDown={handleKeyDown}
              className="flex-1 min-w-20 border-0 p-0 h-6 focus-visible:ring-0 shadow-none"
            />
          )}
        </div>

        {showSuggestions && suggestions.length > 0 && (
          <div className="absolute z-10 w-full mt-1 bg-popover border rounded-md shadow-lg">
            {suggestions.map((suggestion) => (
              <button
                key={suggestion.name}
                type="button"
                className="w-full px-3 py-2 text-left text-sm hover:bg-accent flex items-center justify-between"
                onClick={() => addTag(suggestion.name)}
              >
                <span>{suggestion.name}</span>
                <span className="text-xs text-muted-foreground">
                  {suggestion.usage_count} uses
                </span>
              </button>
            ))}
          </div>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        Press Enter to add. Lowercase letters, numbers, and hyphens only.
        {tags.length > 0 && ` ${maxTags - tags.length} remaining.`}
      </p>
    </div>
  );
}
