"use client";

import { FolderX } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FileIcon, getFileTypeLabel } from "./file-icon";
import type { BucketFolder, BucketObject } from "@/types/storage";

interface FileListTableProps {
  folders: BucketFolder[];
  objects: BucketObject[];
  isLoading: boolean;
  onFolderClick: (folder: BucketFolder) => void;
}

function formatDate(isoString: string): string {
  const date = new Date(isoString);
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Skeleton row for loading state.
 */
function SkeletonRow({ isFolder }: { isFolder: boolean }) {
  return (
    <TableRow>
      <TableCell>
        <div className="flex items-center gap-2">
          <Skeleton className="h-4 w-4 rounded" />
          <Skeleton className={`h-4 ${isFolder ? "w-32" : "w-48"}`} />
        </div>
      </TableCell>
      <TableCell className="text-right">
        <Skeleton className="h-4 w-16 ml-auto" />
      </TableCell>
      <TableCell>
        <Skeleton className="h-4 w-24" />
      </TableCell>
      <TableCell>
        <Skeleton className="h-4 w-16" />
      </TableCell>
    </TableRow>
  );
}

/**
 * Loading skeleton table with realistic distribution of folders and files.
 */
function LoadingSkeleton() {
  return (
    <div className="border rounded-lg overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[50%]">Name</TableHead>
            <TableHead className="text-right">Size</TableHead>
            <TableHead>Modified</TableHead>
            <TableHead>Type</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {/* Simulate 3 folders */}
          <SkeletonRow isFolder />
          <SkeletonRow isFolder />
          <SkeletonRow isFolder />
          {/* Simulate 4 files */}
          <SkeletonRow isFolder={false} />
          <SkeletonRow isFolder={false} />
          <SkeletonRow isFolder={false} />
          <SkeletonRow isFolder={false} />
        </TableBody>
      </Table>
    </div>
  );
}

export function FileListTable({
  folders,
  objects,
  isLoading,
  onFolderClick,
}: FileListTableProps) {
  const hasItems = folders.length > 0 || objects.length > 0;

  // Show skeleton table during initial load
  if (isLoading && !hasItems) {
    return <LoadingSkeleton />;
  }

  if (!hasItems) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-muted-foreground border rounded-lg">
        <FolderX className="h-12 w-12 mb-3 opacity-40" />
        <p className="font-medium">This folder is empty</p>
        <p className="text-sm mt-1">No files or subfolders found at this path</p>
      </div>
    );
  }

  return (
    <div className="border rounded-lg overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[50%]">Name</TableHead>
            <TableHead className="text-right">Size</TableHead>
            <TableHead>Modified</TableHead>
            <TableHead>Type</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {/* Folders first */}
          {folders.map((folder) => (
            <TableRow
              key={folder.prefix}
              className="cursor-pointer hover:bg-muted/50"
              onClick={() => onFolderClick(folder)}
            >
              <TableCell className="font-medium">
                <div className="flex items-center gap-2">
                  <FileIcon name={folder.name} isFolder />
                  <span className="truncate">{folder.name}</span>
                </div>
              </TableCell>
              <TableCell className="text-right text-muted-foreground">
                —
              </TableCell>
              <TableCell className="text-muted-foreground">—</TableCell>
              <TableCell className="text-muted-foreground">Folder</TableCell>
            </TableRow>
          ))}

          {/* Then files */}
          {objects.map((obj) => (
            <TableRow key={obj.key}>
              <TableCell className="font-medium">
                <div className="flex items-center gap-2">
                  <FileIcon name={obj.name} />
                  <span className="truncate" title={obj.key}>
                    {obj.name}
                  </span>
                </div>
              </TableCell>
              <TableCell className="text-right font-mono text-sm">
                {obj.size_formatted.formatted}
              </TableCell>
              <TableCell className="text-sm text-muted-foreground">
                {formatDate(obj.last_modified)}
              </TableCell>
              <TableCell className="text-sm text-muted-foreground">
                {getFileTypeLabel(obj.name)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
