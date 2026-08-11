"use client";

import { useCallback, useEffect, useState } from "react";
import { AppNav } from "@/components/app-nav";
import { ClusterTiles } from "@/components/cluster-tiles";
import { StarredSection } from "@/components/starred-section";
import { WorkspacesList } from "@/components/workspaces-list";
import { catalystLoginUrl, establishSession, getFreshToken } from "@/lib/session";

export default function LandingPage() {
  const [authed, setAuthed] = useState<boolean | null>(null);

  useEffect(() => {
    // A missing/expired cookie no longer means signed out — the BFF session
    // can mint a fresh token. Only a failed refresh shows the sign-in card.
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

  return (
    <AppNav active="workspaces">
      <div className="space-y-8">
        {authed === false ? (
          <div className="rounded-lg border bg-card p-8 text-center">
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
          </div>
        ) : (
          <>
            {/* Starred first — it is why the page was opened; the cluster
                tiles below it are ambient context (spec e9523fa8 D16). */}
            <StarredSection />
            <section>
              <h1 className="text-2xl font-semibold tracking-tight mb-4">Cluster</h1>
              <ClusterTiles onAuthError={onAuthError} />
            </section>
            <WorkspacesList onAuthError={onAuthError} />
          </>
        )}
      </div>
    </AppNav>
  );
}
