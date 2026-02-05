"use client";

import { useState, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { CronPreview } from "./cron-preview";
import { CRON_PRESETS, COMMON_TIMEZONES } from "@/types/scheduler";
import { validateCron } from "@/lib/scheduler-api";
import { CheckCircle, XCircle, ChevronDown } from "lucide-react";
import cronstrue from "cronstrue";

interface CronBuilderProps {
  value: string;
  onChange: (value: string) => void;
  timezone: string;
  onTimezoneChange: (value: string) => void;
}

export function CronBuilder({
  value,
  onChange,
  timezone,
  onTimezoneChange,
}: CronBuilderProps) {
  const [isValid, setIsValid] = useState<boolean | null>(null);
  const [description, setDescription] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!value || value.trim().length < 9) {
      setIsValid(null);
      setDescription("");
      setError(null);
      return;
    }

    // Try local validation first
    try {
      const desc = cronstrue.toString(value);
      setDescription(desc);
      setIsValid(true);
      setError(null);
    } catch {
      // Fall back to API validation
      validateCron(value).then((result) => {
        if (result.data) {
          setIsValid(result.data.valid);
          setDescription(result.data.description || "");
          setError(result.data.error || null);
        }
      });
    }
  }, [value]);

  const handlePresetSelect = (expression: string) => {
    onChange(expression);
  };

  return (
    <div className="space-y-4">
      {/* Cron Expression Input */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="cron-expression">Cron Expression</Label>
          {isValid !== null && (
            <span className="flex items-center gap-1 text-sm">
              {isValid ? (
                <>
                  <CheckCircle className="h-4 w-4 text-green-500" />
                  <span className="text-green-600 dark:text-green-400">Valid</span>
                </>
              ) : (
                <>
                  <XCircle className="h-4 w-4 text-red-500" />
                  <span className="text-red-600 dark:text-red-400">Invalid</span>
                </>
              )}
            </span>
          )}
        </div>
        <div className="flex gap-2">
          <Input
            id="cron-expression"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="* * * * * (min hour day month weekday)"
            className="font-mono"
          />
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="outline" size="icon" aria-label="Common schedules">
                <ChevronDown className="h-4 w-4" />
              </Button>
            </PopoverTrigger>
            <PopoverContent className="w-64 p-0" align="end">
              <div className="p-2">
                <p className="text-sm font-medium text-muted-foreground mb-2">
                  Common Schedules
                </p>
                <div className="space-y-1 max-h-[300px] overflow-y-auto">
                  {CRON_PRESETS.map((preset) => (
                    <button
                      key={preset.expression}
                      className="w-full text-left px-2 py-1.5 text-sm rounded-md hover:bg-muted transition-colors"
                      onClick={() => handlePresetSelect(preset.expression)}
                    >
                      <span className="font-medium">{preset.label}</span>
                      <span className="block text-xs text-muted-foreground font-mono">
                        {preset.expression}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </PopoverContent>
          </Popover>
        </div>
        {description && (
          <p className="text-sm text-muted-foreground">{description}</p>
        )}
        {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      </div>

      {/* Timezone Select */}
      <div className="space-y-2">
        <Label htmlFor="timezone">Timezone</Label>
        <Select value={timezone} onValueChange={onTimezoneChange}>
          <SelectTrigger id="timezone">
            <SelectValue placeholder="Select timezone" />
          </SelectTrigger>
          <SelectContent>
            {COMMON_TIMEZONES.map((tz) => (
              <SelectItem key={tz} value={tz}>
                {tz}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Cron Field Help */}
      <div className="text-xs text-muted-foreground p-2 bg-muted/30 rounded-md font-mono">
        <div className="grid grid-cols-5 gap-2 text-center">
          <span>min</span>
          <span>hour</span>
          <span>day</span>
          <span>month</span>
          <span>weekday</span>
        </div>
        <div className="grid grid-cols-5 gap-2 text-center mt-1">
          <span>0-59</span>
          <span>0-23</span>
          <span>1-31</span>
          <span>1-12</span>
          <span>0-6</span>
        </div>
      </div>

      {/* Preview */}
      {isValid && (
        <CronPreview expression={value} timezone={timezone} count={5} />
      )}
    </div>
  );
}
