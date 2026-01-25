import type { Module, AccessLevel } from "@/types/auth";

export const MODULES: Module[] = [
  "catalog",
  "ingestion",
  "wrangling",
  "query",
  "bi",
  "logs",
  "scheduler",
  "configurations",
  "user_management",
];

export const ACCESS_LEVELS: AccessLevel[] = ["none", "reader", "contributor"];

export const MODULE_DISPLAY_NAMES: Record<Module, string> = {
  catalog: "Catalog",
  ingestion: "Ingestion",
  wrangling: "Wrangling",
  query: "Query",
  bi: "Insights",
  logs: "Logs",
  scheduler: "Scheduler",
  configurations: "Configurations",
  user_management: "User Management",
};
