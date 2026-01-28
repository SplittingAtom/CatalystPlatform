"use client";

import { useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { CronBuilder } from "./cron-builder";
import { IngestionConfigForm } from "./ingestion-config-form";
import { GitBranch, Upload, Search, Code, Loader2 } from "lucide-react";
import type { JobCreate, JobType, IngestionJobConfig } from "@/types/scheduler";

interface CreateJobDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (job: JobCreate) => Promise<void>;
}

const JOB_TYPE_OPTIONS: Array<{
  value: JobType;
  label: string;
  description: string;
  icon: typeof GitBranch;
}> = [
  {
    value: "pipeline",
    label: "Pipeline",
    description: "Run a data transformation pipeline",
    icon: GitBranch,
  },
  {
    value: "ingestion",
    label: "Ingestion",
    description: "Ingest data from files or APIs",
    icon: Upload,
  },
  {
    value: "query",
    label: "Query",
    description: "Execute a SQL query",
    icon: Search,
  },
  {
    value: "script",
    label: "Script",
    description: "Run a custom script",
    icon: Code,
  },
];

export function CreateJobDialog({
  open,
  onOpenChange,
  onSubmit,
}: CreateJobDialogProps) {
  const [isLoading, setIsLoading] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [jobType, setJobType] = useState<JobType>("query");
  const [cronExpression, setCronExpression] = useState("0 * * * *");
  const [timezone, setTimezone] = useState("UTC");
  const [tags, setTags] = useState("");
  const [ingestionConfig, setIngestionConfig] = useState<Partial<IngestionJobConfig>>({
    source_type: "api",
    target_table: "",
  });
  const [queryConfig, setQueryConfig] = useState({ sql: "", target_table: "" });
  const [scriptConfig, setScriptConfig] = useState({ language: "sql", code: "" });

  const resetForm = () => {
    setName("");
    setDescription("");
    setJobType("query");
    setCronExpression("0 * * * *");
    setTimezone("UTC");
    setTags("");
    setIngestionConfig({ source_type: "api", target_table: "" });
    setQueryConfig({ sql: "", target_table: "" });
    setScriptConfig({ language: "sql", code: "" });
  };

  const handleSubmit = async () => {
    setIsLoading(true);
    try {
      const job: JobCreate = {
        name,
        description: description || undefined,
        job_type: jobType,
        cron_expression: cronExpression,
        timezone,
        tags: tags
          ? tags
              .split(",")
              .map((t) => t.trim())
              .filter(Boolean)
          : undefined,
        config: getJobConfig(),
      };

      await onSubmit(job);
      resetForm();
      onOpenChange(false);
    } finally {
      setIsLoading(false);
    }
  };

  const getJobConfig = (): Record<string, unknown> => {
    switch (jobType) {
      case "query":
        return queryConfig;
      case "pipeline":
        return { pipeline: [] };
      case "ingestion":
        return ingestionConfig as Record<string, unknown>;
      case "script":
        return scriptConfig;
      default:
        return {};
    }
  };

  const isIngestionConfigValid = () => {
    if (jobType !== "ingestion") return true;
    if (!ingestionConfig.target_table || ingestionConfig.target_table.split(".").length !== 3) {
      return false;
    }
    if (ingestionConfig.source_type === "api" && !ingestionConfig.source_url) {
      return false;
    }
    if ((ingestionConfig.source_type === "file" || ingestionConfig.source_type === "directory") && !ingestionConfig.source_path) {
      return false;
    }
    return true;
  };

  const isValid =
    name.trim().length > 0 &&
    cronExpression.trim().length >= 9 &&
    cronExpression.split(" ").length >= 5 &&
    isIngestionConfigValid();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Create Scheduled Job</DialogTitle>
          <DialogDescription>
            Create a new scheduled job to automate data workflows.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Name */}
          <div className="space-y-2">
            <Label htmlFor="name">Name</Label>
            <Input
              id="name"
              placeholder="e.g., Daily Sales Report"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          {/* Description */}
          <div className="space-y-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              placeholder="What does this job do?"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          {/* Job Type */}
          <div className="space-y-2">
            <Label>Job Type</Label>
            <div className="grid grid-cols-2 gap-3">
              {JOB_TYPE_OPTIONS.map((option) => {
                const Icon = option.icon;
                const isSelected = jobType === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    className={`p-4 rounded-lg border text-left transition-colors ${
                      isSelected
                        ? "border-primary bg-primary/5"
                        : "border-border hover:border-primary/50"
                    }`}
                    onClick={() => setJobType(option.value)}
                  >
                    <div className="flex items-center gap-3">
                      <div
                        className={`p-2 rounded-lg ${
                          isSelected ? "bg-primary/10" : "bg-muted"
                        }`}
                      >
                        <Icon
                          className={`h-4 w-4 ${
                            isSelected ? "text-primary" : "text-muted-foreground"
                          }`}
                        />
                      </div>
                      <div>
                        <p className="font-medium">{option.label}</p>
                        <p className="text-xs text-muted-foreground">
                          {option.description}
                        </p>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Job Configuration */}
          {jobType === "ingestion" && (
            <div className="space-y-2">
              <Label>Ingestion Configuration</Label>
              <div className="border rounded-lg p-4">
                <IngestionConfigForm
                  config={ingestionConfig}
                  onChange={setIngestionConfig}
                />
              </div>
            </div>
          )}

          {jobType === "query" && (
            <div className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="create-sql">SQL Query</Label>
                <textarea
                  id="create-sql"
                  className="w-full h-32 p-3 font-mono text-sm border rounded-md bg-background"
                  value={queryConfig.sql}
                  onChange={(e) => setQueryConfig({ ...queryConfig, sql: e.target.value })}
                  placeholder="SELECT * FROM catalog.namespace.table LIMIT 100"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-query-target">Target Table (optional)</Label>
                <Input
                  id="create-query-target"
                  value={queryConfig.target_table}
                  onChange={(e) => setQueryConfig({ ...queryConfig, target_table: e.target.value })}
                  placeholder="catalog.namespace.table"
                />
              </div>
            </div>
          )}

          {jobType === "script" && (
            <div className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="create-script-language">Language</Label>
                <Select
                  value={scriptConfig.language}
                  onValueChange={(value) => setScriptConfig({ ...scriptConfig, language: value })}
                >
                  <SelectTrigger id="create-script-language">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="sql">SQL</SelectItem>
                    <SelectItem value="python">Python</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-script-code">Code</Label>
                <textarea
                  id="create-script-code"
                  className="w-full h-48 p-3 font-mono text-sm border rounded-md bg-background"
                  value={scriptConfig.code}
                  onChange={(e) => setScriptConfig({ ...scriptConfig, code: e.target.value })}
                  placeholder={
                    scriptConfig.language === "python"
                      ? "# Python script\nimport polars as pl\n\ndf = load_table('catalog.namespace.table')"
                      : "-- SQL script\nSELECT * FROM catalog.namespace.table;"
                  }
                />
              </div>
            </div>
          )}

          {jobType === "pipeline" && (
            <div className="p-4 bg-muted rounded-md">
              <p className="text-sm text-muted-foreground">
                Pipeline operations can be configured after creating the job.
                Use the Wrangling module to build your pipeline, then configure it here.
              </p>
            </div>
          )}

          {/* Schedule */}
          <div className="space-y-2">
            <Label>Schedule</Label>
            <CronBuilder
              value={cronExpression}
              onChange={setCronExpression}
              timezone={timezone}
              onTimezoneChange={setTimezone}
            />
          </div>

          {/* Tags */}
          <div className="space-y-2">
            <Label htmlFor="tags">Tags (optional)</Label>
            <Input
              id="tags"
              placeholder="e.g., sales, daily, reports"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Comma-separated list of tags for organization
            </p>
          </div>
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={isLoading}
          >
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!isValid || isLoading}>
            {isLoading && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            Create Job
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
