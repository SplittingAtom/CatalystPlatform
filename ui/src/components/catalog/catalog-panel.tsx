"use client";

import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { HardDrive } from "lucide-react";
import type { CatalogInfo, CatalogStorageInfo } from "@/lib/api";
import type { DataPolicy } from "@/types/data-policies";
import type { CatalogTree } from "./types";
import { NodePoliciesSection } from "./node-policies-section";

interface CatalogPanelProps {
  info: CatalogInfo;
  tree: CatalogTree;
  storage: CatalogStorageInfo | null;
  storageLoading: boolean;
  policies?: DataPolicy[];
  canReadPolicies?: boolean;
  canWritePolicies?: boolean;
}

export function CatalogPanel({
  info,
  tree,
  storage,
  storageLoading,
  policies = [],
  canReadPolicies = false,
  canWritePolicies = false,
}: CatalogPanelProps) {
  // Count total views across all namespaces in this catalog
  const viewCount = Object.values(tree[info.catalog]?.namespaces ?? {})
    .reduce((sum, ns) => sum + (ns.views?.length ?? 0), 0);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.namespace_count}</div>
            <div className="text-sm text-muted-foreground">Namespaces</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.table_count}</div>
            <div className="text-sm text-muted-foreground">Tables</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{viewCount}</div>
            <div className="text-sm text-muted-foreground">Views</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="flex items-center gap-2">
              <HardDrive className="h-5 w-5 text-muted-foreground" />
              {storageLoading ? (
                <div className="text-lg font-bold text-muted-foreground">...</div>
              ) : storage ? (
                <div className="text-lg font-bold">{storage.size.formatted}</div>
              ) : (
                <div className="text-lg font-bold text-muted-foreground">-</div>
              )}
            </div>
            <div className="text-sm text-muted-foreground">
              S3 Storage
              {storage && !storageLoading && (
                <span className="ml-1 text-xs">({storage.object_count.toLocaleString()} objects)</span>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      <div>
        <h4 className="font-medium mb-3">Namespaces</h4>
        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Name</th>
                <th className="px-4 py-2 text-left font-medium">Tables</th>
                <th className="px-4 py-2 text-left font-medium">Views</th>
              </tr>
            </thead>
            <tbody>
              {info.namespaces.map((ns) => {
                const nsViews = tree[info.catalog]?.namespaces[ns.name]?.views?.length ?? 0;
                return (
                  <tr key={ns.name} className="border-t">
                    <td className="px-4 py-2 font-mono">{ns.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{ns.table_count}</Badge>
                    </td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{nsViews}</Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {canReadPolicies && (
        <NodePoliciesSection
          policies={policies}
          catalogName={info.catalog}
          canCreatePolicy={canWritePolicies}
        />
      )}
    </div>
  );
}
