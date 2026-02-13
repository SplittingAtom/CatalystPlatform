"use client";

import { Code2, FileCode, Loader2, Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getGist } from "@/lib/gists-api";
import type { GistSummary } from "@/types/gists";

interface DataSourceSectionProps {
  dataSourceType: "sql" | "gist";
  setDataSourceType: (type: "sql" | "gist") => void;
  sqlQuery: string;
  setSqlQuery: (sql: string) => void;
  selectedGistId: string | null;
  setSelectedGistId: (id: string | null) => void;
  availableGists: GistSummary[];
  isLoadingGists: boolean;
  dataSourceChanged: boolean;
  setDataSourceChanged: (changed: boolean) => void;
  isExecuting: boolean;
  onApply: () => void;
}

export function DataSourceSection({
  dataSourceType,
  setDataSourceType,
  sqlQuery,
  setSqlQuery,
  selectedGistId,
  setSelectedGistId,
  availableGists,
  isLoadingGists,
  dataSourceChanged,
  setDataSourceChanged,
  isExecuting,
  onApply,
}: DataSourceSectionProps) {
  return (
    <>
      <Tabs
        value={dataSourceType}
        onValueChange={(v) => {
          setDataSourceType(v as "sql" | "gist");
          setDataSourceChanged(true);
        }}
        className="w-full"
      >
        <TabsList className="grid w-full grid-cols-2">
          <TabsTrigger value="sql" className="text-xs">
            <Code2 className="h-3 w-3 mr-1" />
            SQL Query
          </TabsTrigger>
          <TabsTrigger value="gist" className="text-xs">
            <FileCode className="h-3 w-3 mr-1" />
            SQL Gist
          </TabsTrigger>
        </TabsList>

        <TabsContent value="sql" className="space-y-3 mt-3">
          <div className="space-y-2">
            <Label className="text-xs">SQL Query</Label>
            <Textarea
              value={sqlQuery}
              onChange={(e) => {
                setSqlQuery(e.target.value);
                setDataSourceChanged(true);
              }}
              placeholder="SELECT * FROM catalog.namespace.table LIMIT 1000"
              className="font-mono text-xs min-h-[120px] resize-y"
            />
            <p className="text-xs text-muted-foreground">
              Use three-part table names: catalog.namespace.table
            </p>
          </div>
        </TabsContent>

        <TabsContent value="gist" className="space-y-3 mt-3">
          <div className="space-y-2">
            <Label className="text-xs">Select SQL Gist</Label>
            {isLoadingGists ? (
              <div className="flex items-center justify-center py-4">
                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
              </div>
            ) : (
              <Select
                value={selectedGistId || ""}
                onValueChange={async (v) => {
                  setSelectedGistId(v || null);
                  setDataSourceChanged(true);
                  // Fetch full gist content when selected
                  if (v) {
                    const result = await getGist(v);
                    if (result.data) {
                      setSqlQuery(result.data.content);
                    }
                  } else {
                    setSqlQuery("");
                  }
                }}
              >
                <SelectTrigger className="h-9">
                  <SelectValue placeholder="Choose a saved query..." />
                </SelectTrigger>
                <SelectContent>
                  {availableGists.map((gist) => (
                    <SelectItem key={gist.id} value={gist.id}>
                      <span className="truncate">{gist.title}</span>
                    </SelectItem>
                  ))}
                  {availableGists.length === 0 && (
                    <div className="p-2 text-xs text-muted-foreground text-center">
                      No SQL gists found
                    </div>
                  )}
                </SelectContent>
              </Select>
            )}
          </div>
          {selectedGistId && sqlQuery && (
            <div className="space-y-2">
              <Label className="text-xs">Query Preview</Label>
              <div className="p-2 rounded-md bg-muted/50 border font-mono text-xs max-h-[100px] overflow-auto whitespace-pre-wrap">
                {sqlQuery}
              </div>
            </div>
          )}
        </TabsContent>
      </Tabs>

      {/* Apply Data Source Button */}
      <Button
        variant={dataSourceChanged ? "default" : "outline"}
        size="sm"
        className="w-full mt-3"
        onClick={onApply}
        disabled={isExecuting || (!sqlQuery.trim() && !selectedGistId)}
      >
        {isExecuting ? (
          <Loader2 className="mr-2 h-3 w-3 animate-spin" />
        ) : (
          <Play className="mr-2 h-3 w-3" />
        )}
        {dataSourceChanged ? "Apply & Execute" : "Re-execute Query"}
      </Button>
    </>
  );
}
