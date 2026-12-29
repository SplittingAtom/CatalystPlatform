"use client";

import { useEffect, useState } from "react";
import { Boxes, BrainCircuit, Container, FolderGit2, HardDrive, Package, Settings as SettingsIcon } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { AdminReaperPanel } from "@/components/admin-reaper-panel";
import { SshKeysPanel } from "@/components/ssh-keys-panel";
import { VariablesPanel } from "@/components/variables-panel";
import { getMe } from "@/lib/api";

const AREAS = [
  { label: "Runtimes", href: "/runtimes", icon: Boxes, desc: "Every Runtime across users — lifecycle, sparklines, logs" },
  { label: "Containers", href: "/containers", icon: Container, desc: "Runtime images: import from a registry or build a Dockerfile" },
  { label: "Packages", href: "/packages", icon: Package, desc: "Python bundles installed into containers at provision" },
  { label: "AI Model Gateway", href: "/models", icon: BrainCircuit, desc: "Model gateway: aliases, health, and per-editor snippets" },
  { label: "Storage", href: "/storage", icon: HardDrive, desc: "Volumes, Longhorn capacity, per-user usage, orphaned-volume reaper" },
  { label: "Git", href: "/git", icon: FolderGit2, desc: "Forgejo overview: Workspaces, Projects, activity, and disk usage" },
];

/** Admin settings panel for Workspaces, linked from the user badge menu. */
export default function WorkspacesSettingsPage() {
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null);

  useEffect(() => {
    getMe().then((m) => setIsAdmin(m.is_admin)).catch(() => setIsAdmin(false));
  }, []);

  return (
    <AppNav>
      <h1 className="text-2xl font-semibold flex items-center gap-2">
        <SettingsIcon className="h-6 w-6 text-primary" /> Foundry Settings
      </h1>

      {/* Personal section — every user: SSH keys for their own Workloads. */}
      <SshKeysPanel />

      {isAdmin === null ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : !isAdmin ? (
        <Card>
          <CardContent className="text-sm text-muted-foreground">
            Workspaces administration requires an administrator account. Your
            profile and preferences live in the{" "}
            <a href="https://catalyst.atom.splittingatom.io/settings" className="text-primary hover:underline">
              Catalyst user settings
            </a>.
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {AREAS.map(({ label, href, icon: Icon, desc }) => (
              <a key={href} href={href} className="block">
                <Card className="h-full py-4 gap-3">
                  <CardHeader className="px-4">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <Icon className="h-5 w-5 text-primary shrink-0" />
                      {label}
                    </CardTitle>
                    <CardDescription className="text-xs">{desc}</CardDescription>
                  </CardHeader>
                </Card>
              </a>
            ))}
          </div>
          <VariablesPanel level="platform" />
          <AdminReaperPanel onActed={() => {}} />
        </>
      )}
    </AppNav>
  );
}
