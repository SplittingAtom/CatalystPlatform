"use client";

import { useRouter } from "next/navigation";
import {
  ArrowRight,
  BarChart3,
  BookOpen,
  Calendar,
  Code,
  Database,
  FileText,
  HardDrive,
  Key,
  Search,
  Settings,
  Upload,
  Users,
  Wand2,
} from "lucide-react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAuth } from "@/components/auth/auth-provider";
import type { Module } from "@/types/auth";

interface QuickAccessCardProps {
  title: string;
  description: string;
  icon: React.ReactNode;
  onClick: () => void;
  badge?: string;
  disabled?: boolean;
}

function QuickAccessCard({
  title,
  description,
  icon,
  onClick,
  badge,
  disabled,
}: QuickAccessCardProps) {
  return (
    <Card
      className={`group cursor-pointer transition-all hover:shadow-md hover:border-primary/50 ${
        disabled ? "opacity-50 cursor-not-allowed" : ""
      }`}
      onClick={disabled ? undefined : onClick}
    >
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between">
          <div className="p-2 rounded-lg bg-primary/10 text-primary">{icon}</div>
          {badge && (
            <Badge variant="secondary" className="text-xs">
              {badge}
            </Badge>
          )}
        </div>
        <CardTitle className="text-lg mt-3">{title}</CardTitle>
        <CardDescription className="text-sm">{description}</CardDescription>
      </CardHeader>
      <CardContent className="pt-0">
        <div className="flex items-center text-sm text-primary opacity-0 group-hover:opacity-100 transition-opacity">
          <span>Open</span>
          <ArrowRight className="ml-1 h-4 w-4" />
        </div>
      </CardContent>
    </Card>
  );
}

interface HomeTabProps {
  onNavigate: (tab: string) => void;
}

export function HomeTab({ onNavigate }: HomeTabProps) {
  const router = useRouter();
  const { user, canRead, canWrite } = useAuth();

  const workloadModules: Array<{
    id: string;
    title: string;
    description: string;
    icon: React.ReactNode;
    module: Module;
    badge?: string;
  }> = [
    {
      id: "ingestion",
      title: "Ingestion",
      description: "Import data from files, APIs, and external sources into your data lake",
      icon: <Upload className="h-5 w-5" />,
      module: "ingestion",
    },
    {
      id: "wrangling",
      title: "Wrangling",
      description: "Transform and clean your data with visual pipelines or code",
      icon: <Wand2 className="h-5 w-5" />,
      module: "wrangling",
    },
    {
      id: "query",
      title: "Query",
      description: "Write SQL queries to explore and analyze your data",
      icon: <Search className="h-5 w-5" />,
      module: "query",
    },
    {
      id: "bi",
      title: "Insights",
      description: "Create dashboards and visualizations from your data",
      icon: <BarChart3 className="h-5 w-5" />,
      module: "bi",
    },
    {
      id: "notebook",
      title: "Notebook",
      description: "Run Python code in an interactive notebook environment",
      icon: <BookOpen className="h-5 w-5" />,
      module: "notebook",
    },
  ];

  const systemModules: Array<{
    id: string;
    title: string;
    description: string;
    icon: React.ReactNode;
    module: Module;
  }> = [
    {
      id: "catalog",
      title: "Catalog",
      description: "Browse databases, schemas, and tables in your data lake",
      icon: <Database className="h-5 w-5" />,
      module: "catalog",
    },
    {
      id: "logs",
      title: "Logs",
      description: "View application and workload logs",
      icon: <FileText className="h-5 w-5" />,
      module: "logs",
    },
    {
      id: "scheduler",
      title: "Scheduler",
      description: "Schedule and automate recurring jobs",
      icon: <Calendar className="h-5 w-5" />,
      module: "scheduler",
    },
  ];

  const resourceLinks = [
    {
      title: "My Gists",
      description: "Saved queries and code snippets",
      icon: <Code className="h-5 w-5" />,
      onClick: () => {
        const width = 1200;
        const height = 800;
        const left = (window.screen.width - width) / 2;
        const top = (window.screen.height - height) / 2;
        window.open(
          "/gists",
          "gists",
          `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`
        );
      },
    },
    {
      title: "Settings",
      description: "Personal preferences and API keys",
      icon: <Settings className="h-5 w-5" />,
      onClick: () => router.push("/settings"),
    },
  ];

  const adminLinks = [
    {
      title: "User Management",
      description: "Manage users, roles, and groups",
      icon: <Users className="h-5 w-5" />,
      onClick: () => router.push("/user-management"),
      module: "user_management" as Module,
    },
    {
      title: "Configurations",
      description: "System settings and feature flags",
      icon: <HardDrive className="h-5 w-5" />,
      onClick: () => router.push("/configurations"),
      module: "configurations" as Module,
    },
  ];

  const greeting = () => {
    const hour = new Date().getHours();
    if (hour < 12) return "Good morning";
    if (hour < 18) return "Good afternoon";
    return "Good evening";
  };

  return (
    <div className="h-full overflow-auto">
      <div className="max-w-6xl mx-auto py-8 px-4">
        {/* Welcome Section */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold mb-2">
            {greeting()}
            {user?.display_name ? `, ${user.display_name.split(" ")[0]}` : ""}
          </h1>
          <p className="text-muted-foreground text-lg">
            Welcome to Catalyst. What would you like to do today?
          </p>
        </div>

        {/* Workload Modules */}
        <div className="mb-8">
          <h2 className="text-xl font-semibold mb-4 flex items-center gap-2">
            <Wand2 className="h-5 w-5 text-primary" />
            Data Workloads
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {workloadModules.map((module) => (
              <QuickAccessCard
                key={module.id}
                title={module.title}
                description={module.description}
                icon={module.icon}
                onClick={() => onNavigate(module.id)}
                badge={module.badge}
                disabled={!canRead(module.module)}
              />
            ))}
          </div>
        </div>

        {/* System Modules */}
        <div className="mb-8">
          <h2 className="text-xl font-semibold mb-4 flex items-center gap-2">
            <Database className="h-5 w-5 text-primary" />
            System
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {systemModules.map((module) => (
              <QuickAccessCard
                key={module.id}
                title={module.title}
                description={module.description}
                icon={module.icon}
                onClick={() => onNavigate(module.id)}
                disabled={!canRead(module.module)}
              />
            ))}
          </div>
        </div>

        {/* Resources & Administration */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          {/* Resources */}
          <div>
            <h2 className="text-xl font-semibold mb-4 flex items-center gap-2">
              <Code className="h-5 w-5 text-primary" />
              Resources
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {resourceLinks.map((link) => (
                <QuickAccessCard
                  key={link.title}
                  title={link.title}
                  description={link.description}
                  icon={link.icon}
                  onClick={link.onClick}
                />
              ))}
            </div>
          </div>

          {/* Administration - only show if user has access */}
          {(canRead("user_management") || canWrite("configurations")) && (
            <div>
              <h2 className="text-xl font-semibold mb-4 flex items-center gap-2">
                <Key className="h-5 w-5 text-primary" />
                Administration
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {adminLinks.map((link) => (
                  <QuickAccessCard
                    key={link.title}
                    title={link.title}
                    description={link.description}
                    icon={link.icon}
                    onClick={link.onClick}
                    disabled={!canRead(link.module)}
                  />
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Quick Tips */}
        <div className="mt-8 p-6 bg-muted/50 rounded-lg">
          <h3 className="font-semibold mb-3">Quick Tips</h3>
          <ul className="space-y-2 text-sm text-muted-foreground">
            <li className="flex items-start gap-2">
              <span className="text-primary">•</span>
              <span>
                Use <strong>Ingestion</strong> to import CSV, JSON, or Parquet files into your data lake
              </span>
            </li>
            <li className="flex items-start gap-2">
              <span className="text-primary">•</span>
              <span>
                <strong>Wrangling</strong> lets you transform data using visual pipelines or Polars/Pandas code
              </span>
            </li>
            <li className="flex items-start gap-2">
              <span className="text-primary">•</span>
              <span>
                Save your SQL queries as <strong>Gists</strong> to reuse them in Insights dashboards
              </span>
            </li>
            <li className="flex items-start gap-2">
              <span className="text-primary">•</span>
              <span>
                Create <strong>Personal API Keys</strong> in Settings to access the API programmatically
              </span>
            </li>
          </ul>
        </div>
      </div>
    </div>
  );
}
