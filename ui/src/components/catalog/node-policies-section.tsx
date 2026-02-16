"use client";

import { useMemo } from "react";
import { EyeOff, Filter, Plus, Shield } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { DataPolicy } from "@/types/data-policies";
import { filterPoliciesForNode } from "@/lib/utils/policy-matching";

interface NodePoliciesSectionProps {
  policies: DataPolicy[];
  catalogName: string;
  namespaceName?: string;
  tableName?: string;
  canCreatePolicy: boolean;
}

export function NodePoliciesSection({
  policies,
  catalogName,
  namespaceName,
  tableName,
  canCreatePolicy,
}: NodePoliciesSectionProps) {
  const filtered = useMemo(
    () => filterPoliciesForNode(policies, catalogName, namespaceName, tableName),
    [policies, catalogName, namespaceName, tableName]
  );

  const createUrl = useMemo(() => {
    const params = new URLSearchParams({ create: "true", catalog: catalogName });
    if (namespaceName) params.set("namespace", namespaceName);
    if (tableName) params.set("table", tableName);
    return `/settings/data-policies?${params.toString()}`;
  }, [catalogName, namespaceName, tableName]);

  return (
    <div>
      <h4 className="font-medium mb-3 flex items-center gap-2">
        <Shield className="h-4 w-4" />
        Data Policies
        {filtered.length > 0 && (
          <Badge variant="secondary" className="text-xs">
            {filtered.length}
          </Badge>
        )}
        {canCreatePolicy && (
          <a
            href={createUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="ml-auto"
          >
            <Button variant="outline" size="sm" className="h-7 text-xs">
              <Plus className="h-3.5 w-3.5 mr-1" />
              Create Policy
            </Button>
          </a>
        )}
      </h4>

      {filtered.length === 0 ? (
        <div className="text-sm text-muted-foreground py-4 text-center border rounded-md">
          No data policies apply to this resource
        </div>
      ) : (
        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Name</th>
                <th className="px-4 py-2 text-left font-medium">Type</th>
                <th className="px-4 py-2 text-left font-medium">Effect</th>
                <th className="px-4 py-2 text-left font-medium">Priority</th>
                <th className="px-4 py-2 text-left font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((policy) => (
                <tr key={policy.id} className="border-t">
                  <td className="px-4 py-2 font-medium">{policy.name}</td>
                  <td className="px-4 py-2">
                    <PolicyTypeBadge type={policy.policy_type} />
                  </td>
                  <td className="px-4 py-2">
                    <PolicyEffectBadge type={policy.policy_type} effect={policy.effect} />
                  </td>
                  <td className="px-4 py-2">{policy.priority}</td>
                  <td className="px-4 py-2">
                    <Badge variant={policy.is_enabled ? "default" : "secondary"}>
                      {policy.is_enabled ? "Enabled" : "Disabled"}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function PolicyTypeBadge({ type }: { type: DataPolicy["policy_type"] }) {
  if (type === "masking") {
    return (
      <Badge variant="outline" className="gap-1 text-purple-600 border-purple-300">
        <EyeOff className="h-3 w-3" />
        Masking
      </Badge>
    );
  }
  if (type === "row_filter") {
    return (
      <Badge variant="outline" className="gap-1 text-blue-600 border-blue-300">
        <Filter className="h-3 w-3" />
        Row Filter
      </Badge>
    );
  }
  return (
    <Badge variant="outline" className="gap-1">
      <Shield className="h-3 w-3" />
      Access
    </Badge>
  );
}

function PolicyEffectBadge({ type, effect }: { type: DataPolicy["policy_type"]; effect: string }) {
  if (type === "masking" || type === "row_filter") {
    return <span className="text-xs text-muted-foreground">&mdash;</span>;
  }
  if (effect === "deny") {
    return <Badge variant="destructive">Deny</Badge>;
  }
  return <Badge variant="default" className="bg-green-600">Allow</Badge>;
}
