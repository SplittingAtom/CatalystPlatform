"use client";

import { useState, useMemo } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Play, Loader2 } from "lucide-react";
import type { Function, FunctionParameter } from "@/types/functions";

interface FunctionTesterProps {
  func: Function;
  onTest: (parameters: Record<string, unknown>) => void;
  isTesting: boolean;
}

function ParameterInput({
  param,
  value,
  onChange,
}: {
  param: FunctionParameter;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  switch (param.type) {
    case "boolean":
      return (
        <div className="flex items-center gap-2">
          <Switch
            checked={Boolean(value)}
            onCheckedChange={onChange}
          />
          <span className="text-sm text-muted-foreground">
            {value ? "true" : "false"}
          </span>
        </div>
      );

    case "integer":
      return (
        <Input
          type="number"
          step="1"
          value={value as number | ""}
          onChange={(e) => {
            const val = e.target.value;
            onChange(val === "" ? "" : parseInt(val, 10));
          }}
          placeholder={
            param.default !== undefined
              ? `Default: ${param.default}`
              : "Enter integer"
          }
          className="h-8"
        />
      );

    case "float":
      return (
        <Input
          type="number"
          step="any"
          value={value as number | ""}
          onChange={(e) => {
            const val = e.target.value;
            onChange(val === "" ? "" : parseFloat(val));
          }}
          placeholder={
            param.default !== undefined
              ? `Default: ${param.default}`
              : "Enter number"
          }
          className="h-8"
        />
      );

    case "list":
    case "dict":
      return (
        <Input
          type="text"
          value={typeof value === "string" ? value : JSON.stringify(value || "")}
          onChange={(e) => {
            try {
              // Try to parse as JSON
              const parsed = JSON.parse(e.target.value);
              onChange(parsed);
            } catch {
              // Keep as string if not valid JSON
              onChange(e.target.value);
            }
          }}
          placeholder={
            param.type === "list"
              ? 'Enter JSON array: ["a", "b"]'
              : 'Enter JSON object: {"key": "value"}'
          }
          className="h-8 font-mono text-xs"
        />
      );

    case "string":
    default:
      return (
        <Input
          type="text"
          value={(value as string) || ""}
          onChange={(e) => onChange(e.target.value)}
          placeholder={
            param.default !== undefined
              ? `Default: ${param.default}`
              : "Enter value"
          }
          className="h-8"
        />
      );
  }
}

export function FunctionTester({ func, onTest, isTesting }: FunctionTesterProps) {
  // Initialize parameter values with defaults
  const initialValues = useMemo(() => {
    const values: Record<string, unknown> = {};
    for (const param of func.parameters) {
      if (param.default !== undefined) {
        values[param.name] = param.default;
      } else {
        values[param.name] = "";
      }
    }
    return values;
  }, [func.parameters]);

  const [paramValues, setParamValues] =
    useState<Record<string, unknown>>(initialValues);

  // Update values when function changes
  useMemo(() => {
    setParamValues(initialValues);
  }, [initialValues]);

  const handleParamChange = (name: string, value: unknown) => {
    setParamValues((prev) => ({
      ...prev,
      [name]: value,
    }));
  };

  const handleTest = () => {
    // Build parameters object, filtering out empty values for optional params
    const params: Record<string, unknown> = {};
    for (const param of func.parameters) {
      const value = paramValues[param.name];
      // Include if required or if a value was provided
      if (param.required || (value !== "" && value !== undefined)) {
        params[param.name] = value;
      }
    }
    onTest(params);
  };

  return (
    <div className="h-full flex flex-col">
      <div className="px-4 py-2 border-b flex items-center justify-between">
        <span className="text-sm font-medium">Test Function</span>
        <Button
          size="sm"
          onClick={handleTest}
          disabled={isTesting || func.status === "error"}
        >
          {isTesting ? (
            <Loader2 className="h-4 w-4 mr-1 animate-spin" />
          ) : (
            <Play className="h-4 w-4 mr-1" />
          )}
          Test
        </Button>
      </div>

      <ScrollArea className="flex-1">
        <div className="p-4 space-y-4">
          {func.parameters.length === 0 ? (
            <div className="text-center text-muted-foreground text-sm py-4">
              This function has no parameters
            </div>
          ) : (
            func.parameters.map((param) => (
              <div key={param.name} className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <Label className="font-mono text-xs">{param.name}</Label>
                  <span className="text-[10px] text-muted-foreground bg-muted px-1.5 py-0.5 rounded">
                    {param.type}
                  </span>
                  {param.required && (
                    <span className="text-[10px] text-red-500">required</span>
                  )}
                </div>
                <ParameterInput
                  param={param}
                  value={paramValues[param.name]}
                  onChange={(value) => handleParamChange(param.name, value)}
                />
                {param.description && (
                  <p className="text-[10px] text-muted-foreground">
                    {param.description}
                  </p>
                )}
              </div>
            ))
          )}
        </div>
      </ScrollArea>
    </div>
  );
}
