"use client";

import { useState, useCallback } from "react";
import { Upload, FileUp, AlertCircle, CheckCircle, Files, Plus, TableIcon, Server, Clock, Loader2 } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { previewFile, ingestFile, logWorkload } from "@/lib/api";
import { BulkUpload } from "./bulk-upload";
import { TableSelector } from "./table-selector";
import { ServerSourceIngestion } from "./server-source-ingestion";
import { ScheduledIngestions } from "./scheduled-ingestions";
import { TableSkeleton } from "@/components/ui/loading-skeletons";

function SingleFileUpload() {
  const [file, setFile] = useState<File | null>(null);
  const [fileType, setFileType] = useState<string>("");
  const [preview, setPreview] = useState<{
    schema: Array<{ name: string; type: string }>;
    data: Record<string, unknown[]>;
    total_rows: number;
  } | null>(null);
  const [mode, setMode] = useState<"create" | "append">("create");
  const [domain, setDomain] = useState("");
  const [database, setDatabase] = useState("");
  const [tableName, setTableName] = useState("");
  const [selectedTable, setSelectedTable] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const handleFile = useCallback(async (selectedFile: File) => {
    setFile(selectedFile);
    setError(null);
    setSuccess(null);
    setPreview(null);

    // Detect file type
    const ext = selectedFile.name.split(".").pop()?.toLowerCase() || "";
    let type = "";
    if (ext === "csv") type = "csv";
    else if (ext === "json") type = "json";
    else if (ext === "parquet") type = "parquet";
    else {
      setError("Unsupported file type. Please use CSV, JSON, or Parquet.");
      return;
    }
    setFileType(type);

    // Auto-generate table name
    const baseName = selectedFile.name
      .replace(/\.[^.]+$/, "")
      .toLowerCase()
      .replace(/[^a-z0-9]/g, "_");
    setTableName(baseName);

    // Preview the file
    setLoading(true);
    const result = await previewFile(selectedFile, type);
    setLoading(false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setPreview(result.data);
    }
  }, []);

  const handleDrag = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragActive(false);

      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        handleFile(e.dataTransfer.files[0]);
      }
    },
    [handleFile]
  );

  const handleIngest = async () => {
    if (!file) {
      setError("Please select a file");
      return;
    }

    if (mode === "create" && (!domain || !database || !tableName)) {
      setError("Please fill in all fields");
      return;
    }

    if (mode === "append" && !selectedTable) {
      setError("Please select a table to append to");
      return;
    }

    setLoading(true);
    setError(null);

    let namespace: string;
    let targetTable: string;
    let writeMode: "append" | "overwrite";

    if (mode === "append") {
      // Parse the selected table identifier (catalog.namespace.table)
      const parts = selectedTable.split(".");
      if (parts.length !== 3) {
        setError("Invalid table identifier");
        setLoading(false);
        return;
      }
      namespace = `${parts[0]}.${parts[1]}`;
      targetTable = parts[2];
      writeMode = "append";
    } else {
      namespace = `${domain}.${database}`;
      targetTable = tableName;
      writeMode = "overwrite";
    }

    const result = await ingestFile(namespace, targetTable, file, fileType, writeMode);

    setLoading(false);

    if (result.error) {
      setError(result.error);
      logWorkload("ingestion", "ingest_failed", { file: file.name, error: result.error });
    } else {
      const action = mode === "append" ? "appended" : "ingested";
      setSuccess(`Successfully ${action} ${result.data?.rows_ingested || 0} rows to ${namespace}.${targetTable}`);
      logWorkload("ingestion", "file_ingested", {
        file: file.name,
        table: `${namespace}.${targetTable}`,
        rows: result.data?.rows_ingested,
        mode: writeMode,
      });
      setFile(null);
      setPreview(null);
    }
  };

  return (
    <div className="flex gap-6 h-full">
      {/* Upload Section */}
      <Card className="w-80 lg:w-96 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Upload className="h-5 w-5" />
            Upload Data
          </CardTitle>
          <CardDescription>
            Drag and drop or select a file to ingest (CSV, JSON, Parquet)
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 flex-1 overflow-auto">
          {/* Drop Zone */}
          <div
            onDragEnter={handleDrag}
            onDragLeave={handleDrag}
            onDragOver={handleDrag}
            onDrop={handleDrop}
            className={`border-2 border-dashed rounded-lg p-8 text-center transition-colors ${
              dragActive
                ? "border-primary bg-primary/5"
                : "border-muted-foreground/25 hover:border-muted-foreground/50"
            }`}
          >
            <input
              type="file"
              id="file-upload"
              className="hidden"
              accept=".csv,.json,.parquet"
              onChange={(e) => {
                if (e.target.files?.[0]) {
                  handleFile(e.target.files[0]);
                }
              }}
            />
            <label htmlFor="file-upload" className="cursor-pointer">
              <FileUp className="h-12 w-12 mx-auto mb-4 text-muted-foreground" />
              <p className="text-muted-foreground">
                Drag and drop a file here, or click to select
              </p>
              {file && (
                <div className="mt-4">
                  <Badge variant="secondary" className="text-sm">
                    {file.name} ({(file.size / 1024).toFixed(1)} KB)
                  </Badge>
                </div>
              )}
            </label>
          </div>

          {/* Mode Toggle */}
          <div className="flex gap-2">
            <Button
              variant={mode === "create" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("create")}
              className="flex-1"
            >
              <Plus className="h-4 w-4 mr-1" />
              Create New Table
            </Button>
            <Button
              variant={mode === "append" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("append")}
              className="flex-1"
            >
              <TableIcon className="h-4 w-4 mr-1" />
              Append to Existing
            </Button>
          </div>

          {/* Target Configuration */}
          {mode === "create" ? (
            <div className="space-y-3">
              <div>
                <label className="text-sm font-medium">Catalog</label>
                <Input
                  placeholder="e.g., sales, analytics"
                  value={domain}
                  onChange={(e) => setDomain(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))}
                />
              </div>
              <div>
                <label className="text-sm font-medium">Namespace</label>
                <Input
                  placeholder="e.g., bronze, silver, gold"
                  value={database}
                  onChange={(e) => setDatabase(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))}
                />
                <p className="text-xs text-muted-foreground mt-1">Quality tier: sandbox (experimentation), bronze (raw), silver (cleaned), gold (aggregated)</p>
              </div>
              <div>
                <label className="text-sm font-medium">Table</label>
                <Input
                  placeholder="e.g., orders, customers"
                  value={tableName}
                  onChange={(e) => setTableName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ""))}
                />
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <label className="text-sm font-medium">Select Table</label>
              <TableSelector
                value={selectedTable}
                onChange={setSelectedTable}
                placeholder="Select a table to append data to..."
              />
              <p className="text-xs text-muted-foreground">
                Data will be appended to the selected table. Schema must be compatible.
              </p>
            </div>
          )}

          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {success && (
            <Alert>
              <CheckCircle className="h-4 w-4 text-green-500" />
              <AlertDescription>{success}</AlertDescription>
            </Alert>
          )}

          <Button
            onClick={handleIngest}
            disabled={
              !file ||
              loading ||
              (mode === "create" && (!domain || !database || !tableName)) ||
              (mode === "append" && !selectedTable)
            }
            className="w-full"
          >
            {loading ? (
              <>
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                Processing...
              </>
            ) : mode === "append" ? (
              "Append Data"
            ) : (
              "Create Table & Ingest"
            )}
          </Button>
        </CardContent>
      </Card>

      {/* Preview Section */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle>Preview</CardTitle>
          <CardDescription>
            {preview
              ? `${preview.total_rows} rows, ${preview.schema.length} columns`
              : "Upload a file to see a preview"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {loading ? (
            <TableSkeleton rows={5} cols={4} />
          ) : preview ? (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b">
                    {preview.schema.map((col) => (
                      <th key={col.name} className="px-3 py-2 text-left font-medium">
                        <div>{col.name}</div>
                        <Badge variant="outline" className="text-xs mt-1">
                          {col.type}
                        </Badge>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {preview.schema[0] &&
                    preview.data[preview.schema[0].name]?.slice(0, 10).map((_, rowIdx) => (
                      <tr key={rowIdx} className="border-b">
                        {preview.schema.map((col) => (
                          <td key={col.name} className="px-3 py-2 font-mono text-xs">
                            {String(preview.data[col.name]?.[rowIdx] ?? "")}
                          </td>
                        ))}
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              No file selected. Upload a file to preview its contents.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function IngestionTab() {
  return (
    <div className="h-full flex flex-col">
      <Tabs defaultValue="single" className="w-full h-full flex flex-col">
        <TabsList className="grid w-full max-w-2xl grid-cols-4 flex-shrink-0">
          <TabsTrigger value="single" className="flex items-center gap-2">
            <Upload className="h-4 w-4" />
            Single File
          </TabsTrigger>
          <TabsTrigger value="bulk" className="flex items-center gap-2">
            <Files className="h-4 w-4" />
            Bulk Upload
          </TabsTrigger>
          <TabsTrigger value="server" className="flex items-center gap-2">
            <Server className="h-4 w-4" />
            Server Source
          </TabsTrigger>
          <TabsTrigger value="scheduled" className="flex items-center gap-2">
            <Clock className="h-4 w-4" />
            Scheduled
          </TabsTrigger>
        </TabsList>
        <TabsContent value="single" className="mt-4 flex-1 overflow-auto">
          <SingleFileUpload />
        </TabsContent>
        <TabsContent value="bulk" className="mt-4 flex-1 overflow-auto">
          <BulkUpload />
        </TabsContent>
        <TabsContent value="server" className="mt-4 flex-1 overflow-auto">
          <ServerSourceIngestion />
        </TabsContent>
        <TabsContent value="scheduled" className="mt-4 flex-1 overflow-auto">
          <ScheduledIngestions />
        </TabsContent>
      </Tabs>
    </div>
  );
}
