"use client";

import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Eye } from "lucide-react";
import type { NamespaceInfo } from "@/lib/api";
import type { DataPolicy } from "@/types/data-policies";
import type { ViewSummary } from "@/types/views";
import { formatTimestamp } from "./utils";
import { NodePoliciesSection } from "./node-policies-section";
import { ErdSection } from "./erd/erd-section";

interface NamespacePanelProps {
  info: NamespaceInfo;
  views: ViewSummary[];
  catalogName?: string;
  policies?: DataPolicy[];
  canReadPolicies?: boolean;
  canWritePolicies?: boolean;
  onRefresh?: () => void;
}

export function NamespacePanel({
  info,
  views,
  catalogName,
  policies = [],
  canReadPolicies = false,
  canWritePolicies = false,
  onRefresh,
}: NamespacePanelProps) {
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.table_count}</div>
            <div className="text-sm text-muted-foreground">Tables</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{views.length}</div>
            <div className="text-sm text-muted-foreground">Views</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold">
              <Badge>{info.properties.quality || "N/A"}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">Quality Tier</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold truncate">{info.namespace}</div>
            <div className="text-sm text-muted-foreground">Namespace</div>
          </CardContent>
        </Card>
      </div>

      {Object.keys(info.properties).length > 0 && (
        <div>
          <h4 className="font-medium mb-3">Namespace Properties</h4>
          <div className="space-y-2 text-sm">
            {Object.entries(info.properties)
              .filter(([key]) => !key.startsWith("er_diagram"))
              .map(([key, value]) => (
              <div key={key} className="flex gap-2">
                <span className="text-muted-foreground w-32">{key}:</span>
                <span className="font-mono">{value || "(empty)"}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div>
        <h4 className="font-medium mb-3">Tables</h4>
        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Name</th>
                <th className="px-4 py-2 text-left font-medium">Last Updated</th>
                <th className="px-4 py-2 text-left font-medium">Snapshot</th>
              </tr>
            </thead>
            <tbody>
              {info.tables.map((table) => (
                <tr key={table.name} className="border-t">
                  <td className="px-4 py-2 font-mono">{table.name}</td>
                  <td className="px-4 py-2 text-xs">
                    {table.error ? (
                      <Badge variant="destructive">Error</Badge>
                    ) : (
                      formatTimestamp(table.last_updated_ms)
                    )}
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {table.current_snapshot_id ? `#${table.current_snapshot_id}` : "N/A"}
                  </td>
                </tr>
              ))}
              {info.tables.length === 0 && (
                <tr>
                  <td colSpan={3} className="px-4 py-4 text-center text-muted-foreground">
                    No tables in this namespace
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {views.length > 0 && (
        <div>
          <h4 className="font-medium mb-3 flex items-center gap-2">
            <Eye className="h-4 w-4 text-purple-500" />
            Views
          </h4>
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Name</th>
                  <th className="px-4 py-2 text-left font-medium">Visibility</th>
                  <th className="px-4 py-2 text-left font-medium">Version</th>
                  <th className="px-4 py-2 text-left font-medium">Updated</th>
                </tr>
              </thead>
              <tbody>
                {views.map((view) => (
                  <tr key={view.id} className="border-t">
                    <td className="px-4 py-2 font-mono">{view.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant={
                        view.visibility === "public" ? "default" :
                        view.visibility === "group" ? "secondary" : "outline"
                      }>
                        {view.visibility}
                      </Badge>
                    </td>
                    <td className="px-4 py-2 font-mono text-xs">v{view.version}</td>
                    <td className="px-4 py-2 text-xs">
                      {new Date(view.updated_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {canReadPolicies && catalogName && (
        <NodePoliciesSection
          policies={policies}
          catalogName={catalogName}
          namespaceName={info.namespace}
          canCreatePolicy={canWritePolicies}
        />
      )}

      {catalogName && (
        <ErdSection
          catalogName={catalogName}
          namespaceName={info.namespace_name}
          tables={info.tables.map((t) => t.name)}
          views={views.map((v) => v.name)}
          properties={info.properties}
          onRefresh={onRefresh}
        />
      )}
    </div>
  );
}
