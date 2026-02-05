"use client";

import {
  ArrowLeft,
  ArrowUp,
  ChevronRight,
  Home,
  RefreshCw,
} from "lucide-react";
import { Button } from "@/components/ui/button";

interface BreadcrumbNavProps {
  prefix: string;
  bucketName: string;
  onNavigate: (prefix: string) => void;
  onHome: () => void;
  onUp: () => void;
  onBack: () => void;
  onRefresh: () => void;
  canGoBack: boolean;
  canGoUp: boolean;
  isLoading: boolean;
}

export function BreadcrumbNav({
  prefix,
  bucketName,
  onNavigate,
  onHome,
  onUp,
  onBack,
  onRefresh,
  canGoBack,
  canGoUp,
  isLoading,
}: BreadcrumbNavProps) {
  // Split prefix into segments for breadcrumb
  const segments = prefix.split("/").filter(Boolean);

  // Build cumulative prefixes for each segment
  const breadcrumbs = segments.map((segment, index) => {
    const pathPrefix = segments.slice(0, index + 1).join("/") + "/";
    return { name: segment, prefix: pathPrefix };
  });

  return (
    <div className="flex items-center gap-2 py-2 px-1 border-b">
      {/* Navigation Buttons */}
      <div className="flex items-center gap-1">
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8"
          onClick={onBack}
          disabled={!canGoBack || isLoading}
          title="Go back"
          aria-label="Go back"
        >
          <ArrowLeft className="h-4 w-4" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8"
          onClick={onUp}
          disabled={!canGoUp || isLoading}
          title="Go up one level"
          aria-label="Go up one level"
        >
          <ArrowUp className="h-4 w-4" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8"
          onClick={onHome}
          disabled={!canGoUp || isLoading}
          title="Go to root"
          aria-label="Go to root"
        >
          <Home className="h-4 w-4" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8"
          onClick={onRefresh}
          disabled={isLoading}
          title="Refresh"
          aria-label="Refresh"
        >
          <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`} />
        </Button>
      </div>

      {/* Divider */}
      <div className="h-6 w-px bg-border" />

      {/* Breadcrumb Path */}
      <nav className="flex items-center flex-1 overflow-hidden">
        <ol className="flex items-center gap-1 text-sm">
          {/* Root / Bucket */}
          <li>
            <button
              className="hover:text-primary hover:underline font-medium"
              onClick={() => onNavigate("")}
            >
              {bucketName}
            </button>
          </li>

          {/* Path Segments */}
          {breadcrumbs.map((crumb, index) => (
            <li key={crumb.prefix} className="flex items-center gap-1">
              <ChevronRight className="h-4 w-4 text-muted-foreground flex-shrink-0" />
              {index === breadcrumbs.length - 1 ? (
                // Current folder (not clickable)
                <span className="font-medium truncate">{crumb.name}</span>
              ) : (
                <button
                  className="hover:text-primary hover:underline truncate"
                  onClick={() => onNavigate(crumb.prefix)}
                >
                  {crumb.name}
                </button>
              )}
            </li>
          ))}
        </ol>
      </nav>
    </div>
  );
}
