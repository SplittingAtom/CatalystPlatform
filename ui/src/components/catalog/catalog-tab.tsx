"use client";

import { useState, useEffect } from "react";
import { ChevronRight, ChevronDown, Database, Table2, Folder } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { getCatalogTree, getTableSchema, getTableMetadata, logWorkload } from "@/lib/api";

interface CatalogTree {
  [domain: string]: {
    databases: {
      [database: string]: {
        tables: string[];
      };
    };
  };
}

interface TableSchema {
  name: string;
  type: string;
}

interface TableMetadata {
  identifier: string;
  location: string;
  properties: Record<string, string>;
}

export function CatalogTab() {
  const [tree, setTree] = useState<CatalogTree>({});
  const [loading, setLoading] = useState(true);
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(new Set());
  const [expandedDatabases, setExpandedDatabases] = useState<Set<string>>(new Set());
  const [selectedTable, setSelectedTable] = useState<string | null>(null);
  const [tableSchema, setTableSchema] = useState<TableSchema[]>([]);
  const [tableMetadata, setTableMetadata] = useState<TableMetadata | null>(null);

  useEffect(() => {
    loadCatalog();
  }, []);

  async function loadCatalog() {
    setLoading(true);
    const result = await getCatalogTree();
    if (result.data) {
      setTree(result.data.tree);
    }
    setLoading(false);
  }

  async function selectTable(domain: string, database: string, table: string) {
    const tableId = `${domain}.${database}.${table}`;
    setSelectedTable(tableId);

    logWorkload("catalog", "table_selected", { table: tableId });

    const [schemaResult, metadataResult] = await Promise.all([
      getTableSchema(`${domain}.${database}`, table),
      getTableMetadata(`${domain}.${database}`, table),
    ]);

    if (schemaResult.data) {
      setTableSchema(schemaResult.data.schema);
    }
    if (metadataResult.data) {
      setTableMetadata(metadataResult.data as TableMetadata);
    }
  }

  function toggleDomain(domain: string) {
    const newExpanded = new Set(expandedDomains);
    if (newExpanded.has(domain)) {
      newExpanded.delete(domain);
    } else {
      newExpanded.add(domain);
    }
    setExpandedDomains(newExpanded);
  }

  function toggleDatabase(key: string) {
    const newExpanded = new Set(expandedDatabases);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
    }
    setExpandedDatabases(newExpanded);
  }

  return (
    <div className="flex gap-6 h-full">
      {/* Catalog Tree */}
      <Card className="w-80 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" />
            Catalog
          </CardTitle>
          <CardDescription>Browse domains, databases, and tables</CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          <ScrollArea className="h-full">
            {loading ? (
              <div className="text-center py-8 text-muted-foreground">Loading...</div>
            ) : Object.keys(tree).length === 0 ? (
              <div className="text-center py-8 text-muted-foreground">
                No tables found. Use the Ingestion tab to add data.
              </div>
            ) : (
              <div className="space-y-1">
                {Object.entries(tree).map(([domain, data]) => (
                  <div key={domain}>
                    <button
                      onClick={() => toggleDomain(domain)}
                      className="flex items-center gap-2 w-full px-2 py-1.5 hover:bg-accent rounded text-left"
                    >
                      {expandedDomains.has(domain) ? (
                        <ChevronDown className="h-4 w-4" />
                      ) : (
                        <ChevronRight className="h-4 w-4" />
                      )}
                      <Folder className="h-4 w-4 text-blue-500" />
                      <span className="font-medium">{domain}</span>
                    </button>

                    {expandedDomains.has(domain) && (
                      <div className="ml-4">
                        {Object.entries(data.databases).map(([database, dbData]) => {
                          const dbKey = `${domain}.${database}`;
                          return (
                            <div key={dbKey}>
                              <button
                                onClick={() => toggleDatabase(dbKey)}
                                className="flex items-center gap-2 w-full px-2 py-1.5 hover:bg-accent rounded text-left"
                              >
                                {expandedDatabases.has(dbKey) ? (
                                  <ChevronDown className="h-4 w-4" />
                                ) : (
                                  <ChevronRight className="h-4 w-4" />
                                )}
                                <Database className="h-4 w-4 text-yellow-500" />
                                <span>{database}</span>
                              </button>

                              {expandedDatabases.has(dbKey) && (
                                <div className="ml-8 space-y-0.5">
                                  {dbData.tables.map((table) => {
                                    const tableId = `${domain}.${database}.${table}`;
                                    return (
                                      <button
                                        key={tableId}
                                        onClick={() => selectTable(domain, database, table)}
                                        className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm ${
                                          selectedTable === tableId
                                            ? "bg-primary text-primary-foreground"
                                            : "hover:bg-accent"
                                        }`}
                                      >
                                        <Table2 className="h-3.5 w-3.5" />
                                        <span>{table}</span>
                                      </button>
                                    );
                                  })}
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

      {/* Table Details */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Table2 className="h-5 w-5" />
            {selectedTable || "Select a table"}
          </CardTitle>
          <CardDescription>
            {selectedTable ? "Schema and metadata" : "Click on a table to view details"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {selectedTable ? (
            <div className="space-y-6">
              {/* Schema */}
              <div>
                <h4 className="font-medium mb-3">Schema</h4>
                <div className="border rounded-md overflow-hidden">
                  <table className="w-full text-sm">
                    <thead className="bg-muted">
                      <tr>
                        <th className="px-4 py-2 text-left font-medium">Column</th>
                        <th className="px-4 py-2 text-left font-medium">Type</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tableSchema.map((field, i) => (
                        <tr key={i} className="border-t">
                          <td className="px-4 py-2 font-mono">{field.name}</td>
                          <td className="px-4 py-2">
                            <Badge variant="secondary">{field.type}</Badge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Metadata */}
              {tableMetadata && (
                <div>
                  <h4 className="font-medium mb-3">Metadata</h4>
                  <div className="space-y-2 text-sm">
                    <div className="flex gap-2">
                      <span className="text-muted-foreground w-24">Location:</span>
                      <span className="font-mono text-xs truncate">{tableMetadata.location}</span>
                    </div>
                    {Object.entries(tableMetadata.properties).slice(0, 5).map(([key, value]) => (
                      <div key={key} className="flex gap-2">
                        <span className="text-muted-foreground w-24">{key}:</span>
                        <span>{value}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              Select a table from the catalog to view its schema and metadata.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
