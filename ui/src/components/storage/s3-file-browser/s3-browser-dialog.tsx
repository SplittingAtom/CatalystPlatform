"use client";

import { useEffect } from "react";
import { AlertCircle, FolderOpen, KeyRound, Loader2, ServerOff, ShieldX } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useS3Browser } from "./use-s3-browser";
import { BucketMetricsCard } from "./bucket-metrics-card";
import { BreadcrumbNav } from "./breadcrumb-nav";
import { FileListTable } from "./file-list-table";
import type { StorageBucket } from "@/types/storage";

/**
 * Parse error message and return appropriate icon and title.
 */
function getErrorDetails(error: string): {
  icon: React.ReactNode;
  title: string;
  description: string;
} {
  const lowerError = error.toLowerCase();

  if (lowerError.includes("access denied") || lowerError.includes("forbidden") || lowerError.includes("403")) {
    return {
      icon: <ShieldX className="h-4 w-4" />,
      title: "Access Denied",
      description: "You don't have permission to access this bucket. Check your S3 credentials and bucket policy.",
    };
  }

  if (lowerError.includes("not found") || lowerError.includes("404") || lowerError.includes("nosuchbucket")) {
    return {
      icon: <ServerOff className="h-4 w-4" />,
      title: "Bucket Not Found",
      description: "The S3 bucket could not be found. It may have been deleted or the name is incorrect.",
    };
  }

  if (lowerError.includes("credentials") || lowerError.includes("invalid") || lowerError.includes("signature")) {
    return {
      icon: <KeyRound className="h-4 w-4" />,
      title: "Invalid Credentials",
      description: "The S3 credentials are invalid or expired. Please update the bucket configuration.",
    };
  }

  if (lowerError.includes("timeout") || lowerError.includes("connection")) {
    return {
      icon: <ServerOff className="h-4 w-4" />,
      title: "Connection Error",
      description: "Unable to connect to the S3 endpoint. Please check network connectivity.",
    };
  }

  return {
    icon: <AlertCircle className="h-4 w-4" />,
    title: "Error",
    description: error,
  };
}

/**
 * Error alert component with contextual error messages.
 */
function ErrorAlert({ error }: { error: string }) {
  const { icon, title, description } = getErrorDetails(error);
  return (
    <Alert variant="destructive" className="mb-4">
      {icon}
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{description}</AlertDescription>
    </Alert>
  );
}

interface S3BrowserDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  bucket: StorageBucket;
}

export function S3BrowserDialog({
  open,
  onOpenChange,
  bucket,
}: S3BrowserDialogProps) {
  const {
    data,
    isLoading,
    error,
    currentPrefix,
    navigateTo,
    navigateUp,
    navigateHome,
    navigateBack,
    refresh,
    loadMore,
    canGoBack,
    canGoUp,
  } = useS3Browser(bucket.id);

  // Load initial data when dialog opens
  useEffect(() => {
    if (open && !data && !isLoading) {
      refresh();
    }
  }, [open, data, isLoading, refresh]);

  // Reset state when bucket changes
  useEffect(() => {
    if (open) {
      navigateHome();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Only reset on bucket.id change, not on open/navigateHome changes
  }, [bucket.id]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-[1000px] max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderOpen className="h-5 w-5" />
            Browse: {bucket.name}
          </DialogTitle>
          <DialogDescription>
            Explore files and folders in {bucket.bucket_name}
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 flex flex-col min-h-0">
          {/* Error Alert */}
          {error && <ErrorAlert error={error} />}

          {/* Bucket Metrics */}
          <BucketMetricsCard metrics={data?.metrics} isLoading={isLoading && !data} />

          {/* Breadcrumb Navigation */}
          <BreadcrumbNav
            prefix={currentPrefix}
            bucketName={bucket.bucket_name}
            onNavigate={navigateTo}
            onHome={navigateHome}
            onUp={navigateUp}
            onBack={navigateBack}
            onRefresh={refresh}
            canGoBack={canGoBack}
            canGoUp={canGoUp}
            isLoading={isLoading}
          />

          {/* File List with loading overlay */}
          <div className="flex-1 overflow-auto mt-2 relative">
            {/* Loading overlay for navigation (when we have data but are loading new content) */}
            {isLoading && data && (
              <div className="absolute inset-0 bg-background/60 backdrop-blur-sm z-10 flex items-center justify-center">
                <div className="flex items-center gap-2 text-muted-foreground">
                  <Loader2 className="h-5 w-5 animate-spin" />
                  <span>Loading...</span>
                </div>
              </div>
            )}
            <FileListTable
              folders={data?.folders ?? []}
              objects={data?.objects ?? []}
              isLoading={isLoading && !data}
              onFolderClick={(folder) => navigateTo(folder.prefix)}
            />
          </div>

          {/* Pagination / Load More */}
          {data && (
            <div className="flex items-center justify-between pt-4 border-t mt-4">
              <div className="text-sm text-muted-foreground">
                {data.folders.length > 0 && data.objects.length > 0 ? (
                  <>
                    {data.folders.length} folder{data.folders.length !== 1 ? "s" : ""},{" "}
                    {data.objects.length} file{data.objects.length !== 1 ? "s" : ""}
                  </>
                ) : data.folders.length > 0 ? (
                  <>{data.folders.length} folder{data.folders.length !== 1 ? "s" : ""}</>
                ) : data.objects.length > 0 ? (
                  <>{data.objects.length} file{data.objects.length !== 1 ? "s" : ""}</>
                ) : (
                  "No items"
                )}
                {data.is_truncated && (
                  <span className="text-muted-foreground/70"> (more available)</span>
                )}
              </div>
              {data.is_truncated && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={loadMore}
                  disabled={isLoading}
                >
                  {isLoading ? (
                    <>
                      <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                      Loading...
                    </>
                  ) : (
                    "Load More"
                  )}
                </Button>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
