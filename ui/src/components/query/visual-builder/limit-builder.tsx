"use client";

import { Hash } from "lucide-react";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LimitConfig } from "../types";

interface LimitBuilderProps {
  limit: LimitConfig;
  onChange: (limit: LimitConfig) => void;
}

export function LimitBuilder({ limit, onChange }: LimitBuilderProps) {
  function handleToggle(enabled: boolean) {
    onChange({ ...limit, enabled });
  }

  function handleValueChange(e: React.ChangeEvent<HTMLInputElement>) {
    const raw = e.target.value;
    if (raw === "") {
      onChange({ ...limit, value: 0 });
      return;
    }
    const parsed = parseInt(raw, 10);
    if (!isNaN(parsed) && parsed >= 0) {
      onChange({ ...limit, value: parsed });
    }
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm font-medium flex items-center gap-1.5">
            <Hash className="h-4 w-4" />
            Limit
          </CardTitle>
          <Switch
            checked={limit.enabled}
            onCheckedChange={handleToggle}
            aria-label="Toggle limit"
          />
        </div>
      </CardHeader>
      {limit.enabled && (
        <CardContent className="pt-0">
          <div className="flex items-center gap-2">
            <Label htmlFor="limit-value" className="text-xs text-muted-foreground shrink-0">
              Max rows
            </Label>
            <Input
              id="limit-value"
              type="number"
              min={1}
              value={limit.value || ""}
              onChange={handleValueChange}
              placeholder="1000"
              className="h-8 text-sm"
            />
          </div>
        </CardContent>
      )}
    </Card>
  );
}
