"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Play, Loader2, BookOpen, Code, Sparkles } from "lucide-react";
import CodeMirror from "@uiw/react-codemirror";
import { python } from "@codemirror/lang-python";
import { oneDark } from "@codemirror/theme-one-dark";
import { useTheme } from "next-themes";
import { useDroppable, useDndMonitor } from "@dnd-kit/core";
import {
  parsePlaygroundCode,
  executePlaygroundCode,
} from "@/lib/functions-api";
import type {
  PlaygroundParameter,
  FunctionInvokeResponse,
} from "@/types/functions";

const SAMPLE_FUNCTION = `def hello(name: str = "World"):
    """
    A sample function that greets the user.

    Args:
        name: The name to greet (default: "World")

    Returns:
        A greeting message
    """
    return {"message": f"Hello, {name}!"}`;

interface FunctionPlaygroundProps {
  onTestResult: (result: FunctionInvokeResponse) => void;
}

export function FunctionPlayground({
  onTestResult,
}: FunctionPlaygroundProps) {
  const { resolvedTheme } = useTheme();

  // Mounted ref for cleanup
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Code state
  const [code, setCode] = useState(SAMPLE_FUNCTION);

  // Parsed function info
  const [functionName, setFunctionName] = useState<string | null>("hello");
  const [parameters, setParameters] = useState<PlaygroundParameter[]>([
    { name: "name", type: "str", required: false, default: "World" },
  ]);
  const [parseError, setParseError] = useState<string | null>(null);

  // Parameter values for testing
  const [paramValues, setParamValues] = useState<Record<string, unknown>>({});

  // Test state
  const [isTesting, setIsTesting] = useState(false);

  // Set up droppable for table drag-drop
  const { setNodeRef, isOver } = useDroppable({
    id: "playground-editor-drop",
    data: {
      accepts: ["table"],
    },
  });

  // Handle table drops
  useDndMonitor({
    onDragEnd: (event) => {
      const { active, over } = event;
      if (over?.id === "playground-editor-drop" && active.data.current?.type === "table") {
        const tablePath = active.data.current.tablePath || active.id;
        const insertText = `load_table("${tablePath}")`;
        setCode((prev) => {
          if (!prev) return insertText;
          return prev + "\n" + insertText;
        });
      }
    },
  });

  // CodeMirror theme based on current theme
  const editorTheme = useMemo(() => {
    return resolvedTheme === "dark" || resolvedTheme === "tokyo-night"
      ? oneDark
      : undefined;
  }, [resolvedTheme]);

  // Debounced code parsing
  useEffect(() => {
    const timer = setTimeout(async () => {
      if (!code.trim()) {
        if (mountedRef.current) {
          setFunctionName(null);
          setParameters([]);
          setParseError(null);
        }
        return;
      }

      const result = await parsePlaygroundCode(code);

      // Check if still mounted before updating state
      if (!mountedRef.current) return;

      if (result.error) {
        setParseError(result.error);
        return;
      }

      if (result.data) {
        if (result.data.valid) {
          setFunctionName(result.data.function_name || null);
          setParameters(result.data.parameters);
          setParseError(null);

          // Initialize param values with defaults
          const newValues: Record<string, unknown> = {};
          for (const param of result.data.parameters) {
            if (param.default !== null && param.default !== undefined) {
              newValues[param.name] = param.default;
            }
          }
          setParamValues((prev) => ({ ...newValues, ...prev }));
        } else {
          setParseError(result.data.error || "Invalid code");
        }
      }
    }, 500);

    return () => clearTimeout(timer);
  }, [code]);

  // Handle code changes
  const handleCodeChange = useCallback((newCode: string) => {
    setCode(newCode);
  }, []);

  // Handle parameter value changes
  const handleParamChange = useCallback(
    (paramName: string, value: unknown) => {
      setParamValues((prev) => ({ ...prev, [paramName]: value }));
    },
    []
  );

  // Convert string input to appropriate type
  const parseParamValue = useCallback(
    (value: string, type: string): unknown => {
      if (value === "") return undefined;

      switch (type) {
        case "int":
        case "integer":
          return parseInt(value, 10);
        case "float":
          return parseFloat(value);
        case "bool":
        case "boolean":
          return value.toLowerCase() === "true";
        case "list":
          try {
            return JSON.parse(value);
          } catch {
            return value.split(",").map((s) => s.trim());
          }
        case "dict":
          try {
            return JSON.parse(value);
          } catch {
            return {};
          }
        default:
          return value;
      }
    },
    []
  );

  // Test the function
  const handleTest = useCallback(async () => {
    setIsTesting(true);

    // Build parameters with proper type conversion
    const testParams: Record<string, unknown> = {};
    for (const param of parameters) {
      const value = paramValues[param.name];
      if (value !== undefined && value !== "") {
        testParams[param.name] = value;
      }
    }

    const result = await executePlaygroundCode(code, testParams);

    if (result.data) {
      onTestResult(result.data);
    } else if (result.error) {
      onTestResult({
        success: false,
        result_type: "error",
        execution_time_ms: 0,
        error: result.error,
      });
    }

    setIsTesting(false);
  }, [code, parameters, paramValues, onTestResult]);

  // Render parameter input based on type
  const renderParamInput = useCallback(
    (param: PlaygroundParameter) => {
      const value = paramValues[param.name] ?? param.default ?? "";

      if (param.type === "bool" || param.type === "boolean") {
        return (
          <div className="flex items-center gap-2">
            <Switch
              checked={Boolean(value)}
              onCheckedChange={(checked) =>
                handleParamChange(param.name, checked)
              }
            />
            <span className="text-sm text-muted-foreground">
              {value ? "True" : "False"}
            </span>
          </div>
        );
      }

      return (
        <Input
          value={String(value)}
          onChange={(e) => {
            const parsed = parseParamValue(e.target.value, param.type);
            handleParamChange(param.name, parsed);
          }}
          placeholder={param.default !== undefined ? String(param.default) : ""}
          className="font-mono text-sm"
        />
      );
    },
    [paramValues, handleParamChange, parseParamValue]
  );

  return (
    <div ref={setNodeRef} className="h-full flex flex-col">
      {/* Header */}
      <div className="border-b px-4 py-2 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <span className="font-semibold">Playground</span>
          {functionName && (
            <Badge variant="outline" className="font-mono">
              {functionName}()
            </Badge>
          )}
          {parseError && (
            <Badge variant="destructive" className="text-xs">
              Parse Error
            </Badge>
          )}
        </div>
        <Button size="sm" onClick={handleTest} disabled={isTesting || !functionName}>
          {isTesting ? (
            <Loader2 className="h-4 w-4 mr-1 animate-spin" />
          ) : (
            <Play className="h-4 w-4 mr-1" />
          )}
          Test
        </Button>
      </div>

      {/* Main Content */}
      <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
        {/* Code Editor */}
        <div
          className={`flex-1 min-h-0 overflow-hidden ${
            isOver ? "ring-2 ring-primary ring-inset" : ""
          }`}
        >
          <CodeMirror
            value={code}
            height="100%"
            theme={editorTheme}
            extensions={[python()]}
            onChange={handleCodeChange}
            className="h-full text-sm"
            basicSetup={{
              lineNumbers: true,
              highlightActiveLineGutter: true,
              highlightSpecialChars: true,
              foldGutter: true,
              dropCursor: true,
              allowMultipleSelections: true,
              indentOnInput: true,
              bracketMatching: true,
              closeBrackets: true,
              autocompletion: true,
              rectangularSelection: true,
              crosshairCursor: false,
              highlightActiveLine: true,
              highlightSelectionMatches: true,
              closeBracketsKeymap: true,
              searchKeymap: true,
              foldKeymap: true,
              completionKeymap: true,
              lintKeymap: true,
            }}
          />
        </div>

        {/* Bottom Panel: API Reference + Parameters */}
        <div className="border-t flex-shrink-0 h-[200px] overflow-hidden flex">
          {/* API Reference */}
          <div className="w-1/2 border-r p-3 overflow-auto">
            <div className="flex items-center gap-2 mb-3">
              <BookOpen className="h-4 w-4 text-muted-foreground" />
              <span className="text-sm font-medium">REST API</span>
            </div>
            <div className="space-y-2 text-xs font-mono">
              <div className="bg-muted rounded p-2">
                <div className="text-primary font-semibold mb-1">
                  POST /functions/playground/execute
                </div>
                <pre className="text-muted-foreground whitespace-pre-wrap">
{`{
  "code": "<your function code>",
  "parameters": { "param1": "value1" }
}`}
                </pre>
              </div>
              <div className="bg-muted rounded p-2">
                <div className="text-green-600 dark:text-green-400 font-semibold mb-1">
                  Response:
                </div>
                <pre className="text-muted-foreground whitespace-pre-wrap">
{`{
  "success": true,
  "result_type": "value" | "dataframe",
  "data": { ... },
  "execution_time_ms": 42
}`}
                </pre>
              </div>
            </div>
          </div>

          {/* Test Parameters */}
          <div className="w-1/2 p-3 overflow-auto">
            <div className="flex items-center gap-2 mb-3">
              <Code className="h-4 w-4 text-muted-foreground" />
              <span className="text-sm font-medium">Test Parameters</span>
            </div>
            {parameters.length > 0 ? (
              <div className="space-y-3">
                {parameters.map((param) => (
                  <div key={param.name} className="space-y-1">
                    <div className="flex items-center gap-2">
                      <Label className="text-xs font-mono">{param.name}</Label>
                      <Badge variant="outline" className="text-[10px] px-1">
                        {param.type}
                      </Badge>
                      {!param.required && (
                        <Badge variant="secondary" className="text-[10px] px-1">
                          optional
                        </Badge>
                      )}
                    </div>
                    {renderParamInput(param)}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                {parseError
                  ? parseError
                  : "No parameters detected. Add parameters to your function signature."}
              </p>
            )}
          </div>
        </div>
      </div>

      {/* Drop zone indicator */}
      {isOver && (
        <div className="absolute inset-0 bg-primary/10 flex items-center justify-center pointer-events-none">
          <div className="bg-background border-2 border-dashed border-primary rounded-lg p-6 text-center">
            <p className="font-medium">Drop table to insert load_table()</p>
          </div>
        </div>
      )}
    </div>
  );
}
