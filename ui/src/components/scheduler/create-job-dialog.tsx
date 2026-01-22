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
import { GitBranch, Upload, Search, Code, Loader2 } from "lucide-react";
import type { JobCreate, JobType } from "@/types/scheduler";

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

  const resetForm = () => {
    setName("");
    setDescription("");
    setJobType("query");
    setCronExpression("0 * * * *");
    setTimezone("UTC");
    setTags("");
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
        config: getDefaultConfig(jobType),
      };

      await onSubmit(job);
      resetForm();
      onOpenChange(false);
    } finally {
      setIsLoading(false);
    }
  };

  const getDefaultConfig = (type: JobType): Record<string, unknown> => {
    switch (type) {
      case "query":
        return { sql: "SELECT 1" };
      case "pipeline":
        return { pipeline: [] };
      case "ingestion":
        return { source_type: "file", target_table: "" };
      case "script":
        return { language: "python", code: "" };
      default:
        return {};
    }
  };

  const isValid =
    name.trim().length > 0 &&
    cronExpression.trim().length >= 9 &&
    cronExpression.split(" ").length >= 5;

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
