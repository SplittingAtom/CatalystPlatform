"use client";

/** Forkable Reaction recipes — concrete starting points for the canvas builder. */

import { Activity, AlertTriangle, Bot, GitBranch, ShieldAlert, Sparkles, Workflow } from "lucide-react";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@catalyst/ui";
import type { ReactionCreate } from "@/lib/reactions";

interface Recipe {
  key: string;
  name: string;
  description: string;
  icon: typeof Sparkles;
  trigger: string;
  agent: string;
  output: string;
  recipe: ReactionCreate;
}

const RECIPES: Recipe[] = [
  {
    key: "auto-profiler",
    name: "Auto-Profiler",
    description: "Describes every new table the moment it lands in the catalog.",
    icon: Sparkles,
    trigger: "events:catalog / table.created",
    agent: "profiles the table via MCP",
    output: "agents:results",
    recipe: {
      name: "Auto-Profiler",
      description: "Describes every new table the moment it lands in the catalog.",
      match: { streams: ["events:catalog"], event_types: ["table.created"], subject_glob: "*" },
      dispatch: {
        prompt_template:
          "A new table {{subject.identifier}} was created by {{actor.name}}. Inspect its schema via MCP and report a one-line profile (row shape, likely purpose). correlation {{correlation_id}}",
        runtime: { container_slug: "opencode-agent", timeout_seconds: 300 },
      },
      guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 1, rate_limit_per_min: 0, dead_man: true },
    },
  },
  {
    key: "pii-sentinel",
    name: "PII Sentinel",
    description: "Scans new or changed tables for likely-PII columns and flags them.",
    icon: ShieldAlert,
    trigger: "events:catalog / table.created, table.schema_changed",
    agent: "scans columns for likely PII",
    output: "agents:results",
    recipe: {
      name: "PII Sentinel",
      description: "Scans new or changed tables for likely-PII columns and flags them.",
      match: {
        streams: ["events:catalog", "events:schema"],
        event_types: ["table.created", "table.schema_changed"],
        subject_glob: "*",
      },
      dispatch: {
        prompt_template:
          "Table {{subject.identifier}} was changed by {{actor.name}}. Inspect column names/types via MCP for likely PII (emails, SSNs, names, addresses) and report any flags with column names. correlation {{correlation_id}}",
        runtime: { container_slug: "opencode-agent", timeout_seconds: 300 },
      },
      guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 2, rate_limit_per_min: 10, dead_man: true },
    },
  },
  {
    key: "event-driven-pipeline",
    name: "Event-Driven Pipeline",
    description: "Chains the next transform step as soon as ingestion completes.",
    icon: Workflow,
    trigger: "events:ingestion / ingestion.completed",
    agent: "runs the next transform step",
    output: "agents:results",
    recipe: {
      name: "Event-Driven Pipeline",
      description: "Chains the next transform step as soon as ingestion completes.",
      match: { streams: ["events:ingestion"], event_types: ["ingestion.completed"], subject_glob: "*" },
      dispatch: {
        prompt_template:
          "Ingestion finished for {{subject.identifier}} (correlation {{correlation_id}}, triggered by {{actor.name}}). Run the next transform step into the project's cleaned namespace and report row counts.",
        runtime: { container_slug: "opencode-agent", timeout_seconds: 600 },
      },
      guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 1, rate_limit_per_min: 0, dead_man: true },
    },
  },
  {
    key: "query-cost-watchdog",
    name: "Query Cost Watchdog",
    description: "Reviews expensive queries and suggests concrete optimizations.",
    icon: AlertTriangle,
    trigger: "events:query / query.completed",
    agent: "inspects the query plan",
    output: "agents:results",
    recipe: {
      name: "Query Cost Watchdog",
      description: "Reviews expensive queries and suggests concrete optimizations.",
      match: { streams: ["events:query"], event_types: ["query.completed"], subject_glob: "*" },
      dispatch: {
        prompt_template:
          "Query {{correlation_id}} against {{subject.identifier}} was run by {{actor.name}} and looked expensive. Inspect it via MCP and suggest concrete optimizations (partitioning, predicate pushdown, column pruning).",
        runtime: { container_slug: "opencode-agent", timeout_seconds: 300 },
      },
      guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 1, rate_limit_per_min: 5, dead_man: true },
    },
  },
  {
    key: "autonomous-data-steward",
    name: "Autonomous Data Steward",
    description: "Audits every catalog change against governance policy.",
    icon: GitBranch,
    trigger: "events:catalog / *",
    agent: "audits the change against governance",
    output: "agents:results",
    recipe: {
      name: "Autonomous Data Steward",
      description: "Audits every catalog change against governance policy.",
      match: { streams: ["events:catalog"], event_types: [], subject_glob: "*" },
      dispatch: {
        prompt_template:
          "{{actor.name}} performed {{event_type}} on {{subject.identifier}} (correlation {{correlation_id}}). Audit this change against governance policy via MCP and report compliance status.",
        runtime: { container_slug: "opencode-agent", timeout_seconds: 300 },
      },
      guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 1, rate_limit_per_min: 0, dead_man: true },
    },
  },
];

const BLANK_RECIPE: ReactionCreate = {
  name: "",
  description: "",
  match: { streams: ["events:catalog"], event_types: [], subject_glob: "*" },
  dispatch: {
    prompt_template: "",
    runtime: { container_slug: "opencode-agent", timeout_seconds: 300 },
  },
  guardrails: { dedupe_key: "{{correlation_id}}", max_concurrency: 1, rate_limit_per_min: 0, dead_man: true },
};

export function ReactionGallery({ onFork }: { onFork: (recipe: ReactionCreate) => void }) {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
      {RECIPES.map(({ key, name, description, icon: Icon, trigger, agent, output, recipe }) => (
        <Card key={key} className="h-full">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Icon className="h-5 w-5 text-primary" />
              {name}
            </CardTitle>
            <CardDescription>{description}</CardDescription>
          </CardHeader>
          <CardContent className="flex-1">
            <div className="flex items-center gap-1.5 text-xs text-muted-foreground font-mono flex-wrap">
              <span className="truncate">{trigger}</span>
              <span>→</span>
              <Bot className="h-3 w-3 flex-shrink-0" />
              <span className="truncate">{agent}</span>
              <span>→</span>
              <span className="text-status-success truncate">{output}</span>
            </div>
          </CardContent>
          <CardFooter>
            <button
              onClick={() => onFork(recipe)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary"
            >
              Fork into builder
            </button>
          </CardFooter>
        </Card>
      ))}

      <Card className="border-dashed bg-card/50 items-center justify-center text-center">
        <CardContent className="flex flex-col gap-3 items-center">
          <Activity className="h-5 w-5 text-muted-foreground" />
          <span className="font-semibold">Write your own</span>
          <p className="text-sm text-muted-foreground">Start from a blank reaction and wire up your own trigger → agent → output.</p>
          <button
            onClick={() => onFork(BLANK_RECIPE)}
            className="inline-flex items-center justify-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90"
          >
            Start blank
          </button>
        </CardContent>
      </Card>
    </div>
  );
}
