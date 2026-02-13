"use client";

import { Eye } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Section } from "./shared";
import type { ChartConfig } from "@/types/bi";

interface AppearanceSectionProps {
  chartType: string;
  chartName: string;
  localConfig: Partial<ChartConfig>;
  updateConfig: (key: keyof ChartConfig, value: unknown) => void;
}

export function AppearanceSection({
  chartType,
  chartName,
  localConfig,
  updateConfig,
}: AppearanceSectionProps) {
  return (
    <Section title="Appearance" icon={Eye}>
      <div className="space-y-4">
        {/* Title */}
        <div className="space-y-2">
          <Label className="text-xs">Chart Title</Label>
          <Input
            value={localConfig.title || ""}
            onChange={(e) => updateConfig("title", e.target.value)}
            placeholder={chartName}
            className="h-9"
          />
        </div>

        {/* Show Legend */}
        <div className="flex items-center justify-between">
          <Label className="text-xs">Show Legend</Label>
          <Switch
            checked={localConfig.show_legend ?? true}
            onCheckedChange={(checked) => updateConfig("show_legend", checked)}
          />
        </div>

        {/* Stacked (for bar) */}
        {chartType === "bar" && (
          <div className="flex items-center justify-between">
            <Label className="text-xs">Stacked</Label>
            <Switch
              checked={localConfig.stacked ?? false}
              onCheckedChange={(checked) => updateConfig("stacked", checked)}
            />
          </div>
        )}

        {/* Smooth (for line) */}
        {chartType === "line" && (
          <div className="flex items-center justify-between">
            <Label className="text-xs">Smooth Lines</Label>
            <Switch
              checked={localConfig.smooth ?? false}
              onCheckedChange={(checked) => updateConfig("smooth", checked)}
            />
          </div>
        )}
      </div>
    </Section>
  );
}
