"use client";

import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";

/** Shared shell + top nav for the top-level compute settings pages. */
export function SettingsShell({ active, children }:
  { active: "instances" | "containers" | "packages" | "storage"; children: React.ReactNode }) {
  const header = (
    <TopNav
      brand={
        <a href="/" className="flex items-center gap-2 font-semibold">
          <span className="text-primary">Catalyst</span>
          <span className="text-muted-foreground">Workspaces</span>
        </a>
      }
      items={[
        { label: "Workspaces", href: "/" },
        { label: "Instances", href: "/instances", active: active === "instances" },
        { label: "Containers", href: "/containers", active: active === "containers" },
        { label: "Packages", href: "/packages", active: active === "packages" },
        { label: "Storage", href: "/storage", active: active === "storage" },
      ]}
      right={<ThemeToggle />}
    />
  );
  return (
    <AppShell header={header} mainClassName="px-4 py-6 flex-1 overflow-auto">
      <div className="max-w-5xl mx-auto space-y-6">{children}</div>
    </AppShell>
  );
}
