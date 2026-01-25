"use client";

/**
 * When-Then Form
 * Configuration form for when-then conditional logic (CASE WHEN)
 */

import { useState } from "react";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Plus, X } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";

interface WhenThenCase {
  when: string;
  then: string;
}

interface WhenThenFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function WhenThenForm({ config, onChange }: WhenThenFormProps) {
  const cases = (config.cases as WhenThenCase[]) || [];
  const otherwise = config.otherwise as string | undefined;
  const output_column = (config.output_column as string) || "";

  function handleAddCase() {
    onChange({
      ...config,
      cases: [...cases, { when: "", then: "" }],
    });
  }

  function handleRemoveCase(index: number) {
    const newCases = cases.filter((_, i) => i !== index);
    onChange({ ...config, cases: newCases });
  }

  function handleUpdateCase(index: number, field: "when" | "then", value: string) {
    const newCases = [...cases];
    newCases[index] = { ...newCases[index], [field]: value };
    onChange({ ...config, cases: newCases });
  }

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          Create conditional logic similar to SQL CASE WHEN statements
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label>When-Then Cases</Label>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={handleAddCase}
            className="h-7"
          >
            <Plus className="h-3 w-3 mr-1" />
            Add Case
          </Button>
        </div>

        <div className="space-y-3 max-h-[300px] overflow-y-auto border rounded p-2">
          {cases.length === 0 ? (
            <div className="text-xs text-muted-foreground text-center p-4">
              No cases added yet. Click "Add Case" to begin.
            </div>
          ) : (
            cases.map((caseItem, index) => (
              <div key={index} className="p-3 rounded border bg-muted/30 space-y-2">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-xs font-semibold">Case {index + 1}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 w-6 p-0"
                    onClick={() => handleRemoveCase(index)}
                  >
                    <X className="h-3 w-3" />
                  </Button>
                </div>

                <div className="space-y-1">
                  <Label className="text-xs">When (Condition)</Label>
                  <Textarea
                    placeholder='pl.col("age") > 18'
                    value={caseItem.when}
                    onChange={(e) => handleUpdateCase(index, "when", e.target.value)}
                    className="w-full font-mono text-xs"
                    rows={2}
                  />
                </div>

                <div className="space-y-1">
                  <Label className="text-xs">Then (Value)</Label>
                  <Input
                    type="text"
                    placeholder='"adult"'
                    value={caseItem.then}
                    onChange={(e) => handleUpdateCase(index, "then", e.target.value)}
                    className="w-full font-mono text-xs"
                  />
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="space-y-2">
        <Label>Otherwise (Default Value)</Label>
        <Input
          type="text"
          placeholder='"unknown"'
          value={otherwise ?? ""}
          onChange={(e) =>
            onChange({
              ...config,
              otherwise: e.target.value || undefined,
            })
          }
          className="w-full font-mono"
        />
        <p className="text-xs text-muted-foreground">
          Value to use when no conditions match (optional)
        </p>
      </div>

      <div className="space-y-2">
        <Label>Output Column Name</Label>
        <Input
          type="text"
          placeholder="category"
          value={output_column}
          onChange={(e) => onChange({ ...config, output_column: e.target.value })}
          className="w-full"
        />
      </div>

      <div className="space-y-1 text-xs text-muted-foreground">
        <p className="font-semibold">Example:</p>
        <code className="block bg-muted p-1 rounded">When: pl.col("score") &gt;= 90</code>
        <code className="block bg-muted p-1 rounded">Then: "A"</code>
        <code className="block bg-muted p-1 rounded">When: pl.col("score") &gt;= 80</code>
        <code className="block bg-muted p-1 rounded">Then: "B"</code>
        <code className="block bg-muted p-1 rounded">Otherwise: "C"</code>
      </div>
    </div>
  );
}
