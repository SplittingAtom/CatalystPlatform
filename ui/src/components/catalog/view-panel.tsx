"use client";

import { useState, useCallback, useMemo } from "react";
import { Copy, Check } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { DataPolicy } from "@/types/data-policies";
import type { ViewSummary } from "@/types/views";
import { NodePoliciesSection } from "./node-policies-section";

interface ViewPanelProps {
  view: ViewSummary;
  viewPath: string;
  policies?: DataPolicy[];
  canReadPolicies?: boolean;
  canWritePolicies?: boolean;
}

export function ViewPanel({
  view,
  viewPath,
  policies = [],
  canReadPolicies = false,
  canWritePolicies = false,
}: ViewPanelProps) {
  const [copied, setCopied] = useState(false);

  const handleCopyPath = useCallback(() => {
    try {
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(viewPath);
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = viewPath;
        textArea.style.position = "fixed";
        textArea.style.left = "-9999px";
        document.body.appendChild(textArea);
        textArea.select();
        document.execCommand("copy");
        document.body.removeChild(textArea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Silent fail for clipboard - button state already provides feedback
    }
  }, [viewPath]);

  const viewPathParts = useMemo(() => {
    const parts = viewPath.split(".");
    return {
      catalogName: parts[0],
      namespaceName: parts.slice(1, -1).join("."),
      viewName: parts[parts.length - 1],
    };
  }, [viewPath]);

  return (
    <div className="space-y-6">
      {/* View Path */}
      <div>
        <h4 className="text-sm font-medium text-muted-foreground mb-2">View Path</h4>
        <div className="flex items-center gap-2">
          <button
            onClick={handleCopyPath}
            className="p-2 hover:bg-accent rounded-md transition-colors"
            title={copied ? "Copied!" : "Copy to clipboard"}
          >
            {copied ? (
              <Check className="h-4 w-4 text-green-500" />
            ) : (
              <Copy className="h-4 w-4 text-muted-foreground" />
            )}
          </button>
          <code className="flex-1 px-3 py-2 bg-muted rounded-md font-mono text-sm">
            {viewPath}
          </code>
        </div>
      </div>

      {/* View Details */}
      <div className="grid grid-cols-2 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{view.version}</div>
            <div className="text-sm text-muted-foreground">Version</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold">
              <Badge variant={view.visibility === "public" ? "default" : view.visibility === "group" ? "secondary" : "outline"}>
                {view.visibility}
              </Badge>
            </div>
            <div className="text-sm text-muted-foreground">Visibility</div>
          </CardContent>
        </Card>
      </div>

      {/* Description */}
      {view.description && (
        <div>
          <h4 className="font-medium mb-2">Description</h4>
          <p className="text-sm text-muted-foreground">{view.description}</p>
        </div>
      )}

      {/* Tags */}
      {view.tags && view.tags.length > 0 && (
        <div>
          <h4 className="font-medium mb-2">Tags</h4>
          <div className="flex flex-wrap gap-2">
            {view.tags.map((tag) => (
              <Badge key={tag.id} variant="outline">
                {tag.name}
              </Badge>
            ))}
          </div>
        </div>
      )}

      {/* Metadata */}
      <div>
        <h4 className="font-medium mb-3">Metadata</h4>
        <div className="space-y-2 text-sm">
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Owner:</span>
            <span>{view.owner_name || view.owner_id}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Stars:</span>
            <span>{view.star_count}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Executions:</span>
            <span>{view.execution_count}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Created:</span>
            <span>{new Date(view.created_at).toLocaleString()}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Updated:</span>
            <span>{new Date(view.updated_at).toLocaleString()}</span>
          </div>
        </div>
      </div>

      {canReadPolicies && (
        <NodePoliciesSection
          policies={policies}
          catalogName={viewPathParts.catalogName}
          namespaceName={viewPathParts.namespaceName}
          tableName={viewPathParts.viewName}
          canCreatePolicy={canWritePolicies}
        />
      )}
    </div>
  );
}
