"use client";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { FilterConfig } from "@/types/bi";

interface FilterControlProps {
  filter: FilterConfig;
  value: unknown;
  onChange: (value: unknown) => void;
}

export function FilterControl({ filter, value, onChange }: FilterControlProps) {
  const handleChange = (newValue: string) => {
    // Convert value based on filter type
    if (filter.filter_type === "range") {
      onChange(parseFloat(newValue) || 0);
    } else {
      onChange(newValue === "__clear__" ? null : newValue);
    }
  };

  const label = filter.label || filter.field;

  switch (filter.filter_type) {
    case "select":
      return (
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs">{label}</Label>
          <Select
            value={value as string || ""}
            onValueChange={handleChange}
          >
            <SelectTrigger className="h-8 text-sm">
              <SelectValue placeholder={`Select ${label}`} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__clear__">All</SelectItem>
              {filter.options?.map((opt) => (
                <SelectItem key={String(opt)} value={String(opt)}>
                  {String(opt)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      );

    case "multi-select":
      // For simplicity, multi-select uses a regular select for now
      return (
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs">{label}</Label>
          <Select
            value={value as string || ""}
            onValueChange={handleChange}
          >
            <SelectTrigger className="h-8 text-sm">
              <SelectValue placeholder={`Select ${label}`} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__clear__">All</SelectItem>
              {filter.options?.map((opt) => (
                <SelectItem key={String(opt)} value={String(opt)}>
                  {String(opt)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      );

    case "range":
      return (
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs">{label}</Label>
          <Input
            type="number"
            value={value as number || ""}
            onChange={(e) => handleChange(e.target.value)}
            placeholder={`Enter ${label}`}
            className="h-8 text-sm"
          />
        </div>
      );

    case "date":
      return (
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs">{label}</Label>
          <Input
            type="date"
            value={value as string || ""}
            onChange={(e) => handleChange(e.target.value)}
            className="h-8 text-sm"
          />
        </div>
      );

    default:
      return (
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs">{label}</Label>
          <Input
            value={value as string || ""}
            onChange={(e) => handleChange(e.target.value)}
            placeholder={`Enter ${label}`}
            className="h-8 text-sm"
          />
        </div>
      );
  }
}
