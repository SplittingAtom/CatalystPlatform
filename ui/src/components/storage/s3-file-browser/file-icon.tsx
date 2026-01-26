"use client";

import {
  File,
  FileCode,
  FileJson,
  FileSpreadsheet,
  FileText,
  Folder,
  Database,
  Archive,
  FileImage,
} from "lucide-react";
import { cn } from "@/lib/utils";

interface FileIconProps {
  name: string;
  isFolder?: boolean;
  className?: string;
}

/**
 * Get the appropriate icon for a file based on its extension.
 */
export function FileIcon({ name, isFolder, className }: FileIconProps) {
  if (isFolder) {
    return <Folder className={cn("h-4 w-4 text-blue-500", className)} />;
  }

  const ext = name.split(".").pop()?.toLowerCase() || "";

  // Data files
  if (ext === "parquet") {
    return <Database className={cn("h-4 w-4 text-purple-500", className)} />;
  }
  if (ext === "csv" || ext === "tsv") {
    return <FileSpreadsheet className={cn("h-4 w-4 text-green-500", className)} />;
  }
  if (ext === "json" || ext === "jsonl" || ext === "ndjson") {
    return <FileJson className={cn("h-4 w-4 text-yellow-500", className)} />;
  }
  if (ext === "avro" || ext === "orc") {
    return <Database className={cn("h-4 w-4 text-orange-500", className)} />;
  }

  // Archive files
  if (["gz", "zip", "tar", "bz2", "xz", "7z", "rar"].includes(ext)) {
    return <Archive className={cn("h-4 w-4 text-amber-500", className)} />;
  }

  // Code files
  if (["py", "js", "ts", "java", "sql", "sh", "yaml", "yml", "xml"].includes(ext)) {
    return <FileCode className={cn("h-4 w-4 text-cyan-500", className)} />;
  }

  // Text files
  if (["txt", "md", "log", "readme"].includes(ext)) {
    return <FileText className={cn("h-4 w-4 text-slate-500", className)} />;
  }

  // Image files
  if (["png", "jpg", "jpeg", "gif", "svg", "webp", "ico"].includes(ext)) {
    return <FileImage className={cn("h-4 w-4 text-pink-500", className)} />;
  }

  // Default
  return <File className={cn("h-4 w-4 text-muted-foreground", className)} />;
}

/**
 * Get file type label for display.
 */
export function getFileTypeLabel(name: string, isFolder?: boolean): string {
  if (isFolder) return "Folder";

  const ext = name.split(".").pop()?.toLowerCase() || "";

  const typeMap: Record<string, string> = {
    parquet: "Parquet",
    csv: "CSV",
    tsv: "TSV",
    json: "JSON",
    jsonl: "JSON Lines",
    ndjson: "NDJSON",
    avro: "Avro",
    orc: "ORC",
    gz: "Gzip",
    zip: "Zip",
    tar: "Tar",
    py: "Python",
    js: "JavaScript",
    ts: "TypeScript",
    sql: "SQL",
    txt: "Text",
    md: "Markdown",
    log: "Log",
    yaml: "YAML",
    yml: "YAML",
    xml: "XML",
    png: "PNG",
    jpg: "JPEG",
    jpeg: "JPEG",
    gif: "GIF",
    svg: "SVG",
  };

  return typeMap[ext] || ext.toUpperCase() || "File";
}
