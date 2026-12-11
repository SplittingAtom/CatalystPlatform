"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, CardContent } from "@catalyst/ui";
import {
  BookOpen, Boxes, Box, GitBranch, LayoutGrid, Package, Server, HardDrive,
  Settings as SettingsIcon, Sparkles, Zap,
} from "lucide-react";
import { AppNav } from "@/components/app-nav";
import { ClusterRail } from "@/components/cluster-rail";
import { RailNav, RailSection } from "@/components/left-rail";
import { StarredSection } from "@/components/starred-section";
import { WorkspaceTiles } from "@/components/workspace-tiles";
import { catalystLoginUrl, establishSession, getFreshToken } from "@/lib/session";

const MANAGE_LINKS = [
  { label: "Runtimes", href: "/runtimes", icon: <Server /> },
  { label: "Containers", href: "/containers", icon: <Boxes /> },
  { label: "Packages", href: "/packages", icon: <Package /> },
  { label: "Models", href: "/models", icon: <Box /> },
  { label: "Storage", href: "/storage", icon: <HardDrive /> },
  { label: "Git", href: "/git", icon: <GitBranch /> },
  { label: "Settings", href: "/settings", icon: <SettingsIcon /> },
];

const EXPLORE_LINKS = [
  { label: "Apps", href: "/apps", icon: <LayoutGrid /> },
  { label: "Event Hub", href: "/event-hub", icon: <Zap /> },
  { label: "Docs", href: "/docs", icon: <BookOpen /> },
];

export default function LandingPage() {
  const [authed, setAuthed] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    establishSession()
      .then(() => getFreshToken())
      .then((token) => {
        if (!cancelled) setAuthed(token !== null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const onAuthError = useCallback(() => setAuthed(false), []);

  if (authed === false) {
    return (
      <AppNav active="workspaces">
        <Card className="max-w-md mx-auto text-center">
          <CardContent>
            <h1 className="text-xl font-semibold">Sign in to Catalyst</h1>
            <p className="text-sm text-muted-foreground mt-2">
              Foundry uses your Catalyst session. Sign in to the Data Lake, then return here.
            </p>
            <a
              href={catalystLoginUrl()}
              className="inline-block mt-4 rounded-md bg-primary text-primary-foreground px-4 py-2 text-sm font-medium"
            >
              Go to sign in
            </a>
          </CardContent>
        </Card>
      </AppNav>
    );
  }

  const sidebar = (
    <>
      <ClusterRail onAuthError={onAuthError} />
      <RailSection title="Manage">
        <RailNav items={MANAGE_LINKS} />
      </RailSection>
      <RailSection title="Explore">
        <RailNav items={EXPLORE_LINKS} />
      </RailSection>
    </>
  );

  return (
    <AppNav active="workspaces" sidebar={sidebar}>
      {/* Starred first — it is why the page was opened (spec e9523fa8 D16). */}
      <StarredSection />
      <WorkspaceTiles onAuthError={onAuthError} />
      {/* subtle wordmark row keeps the empty-state page from feeling bare */}
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground pt-2">
        <Sparkles className="h-3.5 w-3.5" /> Catalyst Foundry
      </p>
    </AppNav>
  );
}
