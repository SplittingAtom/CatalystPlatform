"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { Upload, X } from "lucide-react";
import { cn } from "@/lib/utils";

const ACCEPTED_EXTENSIONS = new Set(["csv", "tsv", "parquet", "arrow", "feather"]);
const MAX_FILE_SIZE = 500 * 1024 * 1024; // 500MB

function getFileExtension(file: File): string | null {
  const parts = file.name.split(".");
  return parts.length > 1 ? parts.pop()!.toLowerCase() : null;
}

function isAcceptedFile(file: File): boolean {
  const ext = getFileExtension(file);
  return ext !== null && ACCEPTED_EXTENSIONS.has(ext);
}

interface FileDropZoneProps {
  onFileSelected: (file: File) => void;
}

export function FileDropZone({ onFileSelected }: FileDropZoneProps) {
  const [dragActive, setDragActive] = useState(false);
  const [invalidFile, setInvalidFile] = useState(false);
  const [sizeError, setSizeError] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const invalidTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showInvalid = useCallback((isSizeError?: boolean) => {
    setInvalidFile(true);
    setSizeError(isSizeError ?? false);
    if (invalidTimerRef.current) clearTimeout(invalidTimerRef.current);
    invalidTimerRef.current = setTimeout(() => {
      setInvalidFile(false);
      setSizeError(false);
    }, 2000);
  }, []);

  useEffect(() => {
    return () => {
      if (invalidTimerRef.current) clearTimeout(invalidTimerRef.current);
    };
  }, []);

  const handleDrag = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragActive(false);

      const file = e.dataTransfer.files?.[0];
      if (!file) return;

      if (!isAcceptedFile(file)) {
        showInvalid();
        return;
      }
      if (file.size > MAX_FILE_SIZE) {
        showInvalid(true);
        return;
      }
      onFileSelected(file);
    },
    [onFileSelected, showInvalid]
  );

  const handleInputChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (!file) return;

      if (file.size > MAX_FILE_SIZE) {
        showInvalid(true);
        return;
      }
      onFileSelected(file);
      // Reset input so the same file can be re-selected
      e.target.value = "";
    },
    [onFileSelected, showInvalid]
  );

  return (
    <div
      className={cn(
        "h-20 flex-shrink-0 border-t flex items-center justify-center cursor-pointer transition-colors",
        "border-dashed border-2 rounded-b-lg mx-1 mb-1",
        invalidFile
          ? "border-destructive bg-destructive/10"
          : dragActive
            ? "border-primary bg-primary/10"
            : "border-muted-foreground/30 hover:border-muted-foreground/50"
      )}
      onDragEnter={handleDrag}
      onDragOver={handleDrag}
      onDragLeave={handleDrag}
      onDrop={handleDrop}
      onClick={() => inputRef.current?.click()}
    >
      <div className="flex flex-col items-center gap-1 pointer-events-none">
        {invalidFile ? (
          <>
            <X className="h-5 w-5 text-destructive" />
            <span className="text-xs text-destructive font-medium">
              {sizeError ? "File exceeds 500MB limit" : "Unsupported file type"}
            </span>
          </>
        ) : (
          <>
            <Upload
              className={cn(
                "h-5 w-5",
                dragActive ? "text-primary animate-bounce" : "text-muted-foreground"
              )}
            />
            <span
              className={cn(
                "text-xs text-center px-2",
                dragActive ? "text-primary font-medium" : "text-muted-foreground"
              )}
            >
              {dragActive ? "Drop to import" : "Drop CSV, Parquet, or Arrow files"}
            </span>
          </>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".csv,.tsv,.parquet,.arrow,.feather"
        className="hidden"
        onChange={handleInputChange}
      />
    </div>
  );
}
