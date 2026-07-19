"use client";

import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";
import { UserMenu } from "@/components/user-menu";

export type NavKey = "workspaces" | "instances" | "containers" | "packages" | "storage" | "docs";

/** Catalyst-style top navigation shared by every Workspaces page: brand,
 * grouped nav items, and a right-side utility cluster (Data Lake link,
 * theme toggle, user badge with role-aware menu). */
export function AppNav({ active, children, wide = false }:
  { active?: NavKey; children: React.ReactNode; wide?: boolean }) {
  const header = (
    <TopNav
      brand={
        <a href="/" className="flex items-center gap-2 font-semibold">
          <span className="text-primary">Catalyst</span>
          <span className="text-muted-foreground">Workspaces</span>
        </a>
      }
      items={[
        { label: "Workspaces", href: "/", active: active === "workspaces" },
        { label: "Instances", href: "/instances", active: active === "instances" },
        { label: "Containers", href: "/containers", active: active === "containers" },
        { label: "Packages", href: "/packages", active: active === "packages" },
        { label: "Storage", href: "/storage", active: active === "storage" },
        { label: "Docs", href: "/docs", active: active === "docs" },
      ]}
      right={
        <div className="flex items-center gap-3">
          <a href="https://catalyst.atom.splittingatom.io"
            className="text-sm text-muted-foreground hover:text-foreground">
            Data Lake →
          </a>
          <ThemeToggle />
          <UserMenu />
        </div>
      }
    />
  );
  return (
    <AppShell header={header} mainClassName="px-4 py-6 flex-1 overflow-auto">
      <div className={`${wide ? "max-w-6xl" : "max-w-5xl"} mx-auto space-y-6`}>{children}</div>
    </AppShell>
  );
}
