"use client";

import { useState, useEffect } from "react";
import { ChevronRight, ChevronDown, Database, Table2, Folder, GripVertical } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { getCatalogTree } from "@/lib/api";
import { useDraggable } from "@dnd-kit/core";
import { CatalogTree, DRAG_TYPES, DragTableData } from "./types";

interface TableTreeProps {
  onTableClick?: (domain: string, database: string, table: string) => void;
  draggable?: boolean;
}

// Draggable table item component
function DraggableTableItem({
  domain,
  database,
  table,
  onTableClick,
  draggable,
}: {
  domain: string;
  database: string;
  table: string;
  onTableClick?: (domain: string, database: string, table: string) => void;
  draggable?: boolean;
}) {
  const fullName = `${domain}.${database}.${table}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tree-table-${fullName}`,
    data: {
      type: DRAG_TYPES.TABLE,
      domain,
      database,
      table,
      fullName,
    } as DragTableData,
    disabled: !draggable,
  });

  return (
    <button
      ref={setNodeRef}
      onClick={() => onTableClick?.(domain, database, table)}
      className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
        isDragging ? "opacity-50" : ""
      }`}
      {...(draggable ? { ...attributes, ...listeners } : {})}
    >
      {draggable && (
        <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
      )}
      <Table2 className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="truncate">{table}</span>
    </button>
  );
}

export function TableTree({ onTableClick, draggable = false }: TableTreeProps) {
  const [tree, setTree] = useState<CatalogTree>({});
  const [loading, setLoading] = useState(true);
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(new Set());
  const [expandedDatabases, setExpandedDatabases] = useState<Set<string>>(new Set());

  useEffect(() => {
    loadCatalog();
  }, []);

  async function loadCatalog() {
    setLoading(true);
    const result = await getCatalogTree();
    if (result.data) {
      setTree(result.data.tree);
      // Auto-expand first domain if there's only one
      const domains = Object.keys(result.data.tree);
      if (domains.length === 1) {
        setExpandedDomains(new Set([domains[0]]));
        // Auto-expand first database too
        const databases = Object.keys(result.data.tree[domains[0]].databases);
        if (databases.length === 1) {
          setExpandedDatabases(new Set([`${domains[0]}.${databases[0]}`]));
        }
      }
    }
    setLoading(false);
  }

  function toggleDomain(domain: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedDomains);
    if (newExpanded.has(domain)) {
      newExpanded.delete(domain);
    } else {
      newExpanded.add(domain);
    }
    setExpandedDomains(newExpanded);
  }

  function toggleDatabase(key: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedDatabases);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
    }
    setExpandedDatabases(newExpanded);
  }

  if (loading) {
    return (
      <Card className="w-72 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2 text-base">
            <Database className="h-5 w-5" />
            Tables
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-center py-8 text-muted-foreground">Loading...</div>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card className="w-72 flex-shrink-0 flex flex-col">
      <CardHeader className="flex-shrink-0 pb-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Database className="h-5 w-5" />
          Tables
        </CardTitle>
        <CardDescription className="text-xs">
          {draggable ? "Drag tables to canvas" : "Click to insert table reference"}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex-1 overflow-hidden">
        <ScrollArea className="h-full">
          {Object.keys(tree).length === 0 ? (
            <div className="text-center py-8 text-muted-foreground text-sm">
              No tables found. Use the Ingestion tab to add data.
            </div>
          ) : (
            <div className="space-y-0.5">
              {Object.entries(tree).map(([domain, data]) => (
                <div key={domain}>
                  {/* Domain */}
                  <button
                    onClick={(e) => toggleDomain(domain, e)}
                    className="flex items-center gap-2 w-full px-2 py-1.5 rounded text-left hover:bg-accent"
                  >
                    <span className="hover:bg-accent/50 rounded p-0.5">
                      {expandedDomains.has(domain) ? (
                        <ChevronDown className="h-4 w-4" />
                      ) : (
                        <ChevronRight className="h-4 w-4" />
                      )}
                    </span>
                    <Folder className="h-4 w-4 text-blue-500" />
                    <span className="font-medium text-sm">{domain}</span>
                  </button>

                  {expandedDomains.has(domain) && (
                    <div className="ml-4">
                      {Object.entries(data.databases).map(([database, dbData]) => {
                        const dbKey = `${domain}.${database}`;
                        return (
                          <div key={dbKey}>
                            {/* Database */}
                            <button
                              onClick={(e) => toggleDatabase(dbKey, e)}
                              className="flex items-center gap-2 w-full px-2 py-1.5 rounded text-left hover:bg-accent"
                            >
                              <span className="hover:bg-accent/50 rounded p-0.5">
                                {expandedDatabases.has(dbKey) ? (
                                  <ChevronDown className="h-4 w-4" />
                                ) : (
                                  <ChevronRight className="h-4 w-4" />
                                )}
                              </span>
                              <Database className="h-4 w-4 text-yellow-500" />
                              <span className="text-sm">{database}</span>
                            </button>

                            {/* Tables */}
                            {expandedDatabases.has(dbKey) && (
                              <div className="ml-8 space-y-0.5">
                                {dbData.tables.map((table) => (
                                  <DraggableTableItem
                                    key={`${dbKey}.${table}`}
                                    domain={domain}
                                    database={database}
                                    table={table}
                                    onTableClick={onTableClick}
                                    draggable={draggable}
                                  />
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </ScrollArea>
      </CardContent>
    </Card>
  );
}
