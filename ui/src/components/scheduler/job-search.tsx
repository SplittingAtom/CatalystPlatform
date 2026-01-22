"use client";

import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Search, Filter } from "lucide-react";
import type { JobType, JobStatus, JobListFilters } from "@/types/scheduler";

interface JobSearchProps {
  filters: Partial<JobListFilters>;
  onChange: (filters: Partial<JobListFilters>) => void;
}

export function JobSearch({ filters, onChange }: JobSearchProps) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      {/* Search Input */}
      <div className="relative flex-1 min-w-[200px]">
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder="Search jobs..."
          value={filters.search || ""}
          onChange={(e) => onChange({ ...filters, search: e.target.value })}
          className="pl-9"
        />
      </div>

      {/* Job Type Filter */}
      <div className="flex items-center gap-2">
        <Filter className="h-4 w-4 text-muted-foreground" />
        <Select
          value={filters.job_type || "all"}
          onValueChange={(value) =>
            onChange({
              ...filters,
              job_type: value === "all" ? undefined : (value as JobType),
            })
          }
        >
          <SelectTrigger className="w-[140px]">
            <SelectValue placeholder="Type" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All Types</SelectItem>
            <SelectItem value="pipeline">Pipeline</SelectItem>
            <SelectItem value="ingestion">Ingestion</SelectItem>
            <SelectItem value="query">Query</SelectItem>
            <SelectItem value="script">Script</SelectItem>
          </SelectContent>
        </Select>
      </div>

      {/* Status Filter */}
      <Select
        value={filters.status || "all"}
        onValueChange={(value) =>
          onChange({
            ...filters,
            status: value === "all" ? undefined : (value as JobStatus),
          })
        }
      >
        <SelectTrigger className="w-[140px]">
          <SelectValue placeholder="Status" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">All Statuses</SelectItem>
          <SelectItem value="enabled">Enabled</SelectItem>
          <SelectItem value="paused">Paused</SelectItem>
          <SelectItem value="disabled">Disabled</SelectItem>
        </SelectContent>
      </Select>

      {/* Sort By */}
      <Select
        value={filters.sort_by || "updated"}
        onValueChange={(value) =>
          onChange({
            ...filters,
            sort_by: value as JobListFilters["sort_by"],
          })
        }
      >
        <SelectTrigger className="w-[150px]">
          <SelectValue placeholder="Sort by" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="updated">Last Updated</SelectItem>
          <SelectItem value="created">Created</SelectItem>
          <SelectItem value="name">Name</SelectItem>
          <SelectItem value="next_run">Next Run</SelectItem>
        </SelectContent>
      </Select>
    </div>
  );
}
