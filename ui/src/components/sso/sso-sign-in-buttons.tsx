"use client";

import { useEffect, useState } from "react";
import { Building2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { API_BASE } from "@/lib/api/client";
import { listPublicSsoProviders } from "@/lib/api/sso";
import { buildSsoStartUrl } from "@/lib/sso";
import type { SsoPublicProvider } from "@/types/sso";

interface Props {
  returnTo: string | null;
}

/** "Sign in with <provider>" buttons; renders nothing when none are enabled. */
export function SsoSignInButtons({ returnTo }: Props) {
  const [providers, setProviders] = useState<SsoPublicProvider[]>([]);

  useEffect(() => {
    let cancelled = false;
    listPublicSsoProviders().then((p) => {
      if (!cancelled) setProviders(p);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (providers.length === 0) return null;

  return (
    <div className="space-y-3 px-6 pb-6">
      <div className="flex items-center gap-3 text-xs text-muted-foreground">
        <div className="h-px flex-1 bg-border" />
        <span>or</span>
        <div className="h-px flex-1 bg-border" />
      </div>
      {providers.map((p) => (
        <Button key={p.slug} variant="outline" className="w-full" asChild>
          <a href={buildSsoStartUrl(API_BASE, p.slug, returnTo)}>
            <Building2 className="mr-2 h-4 w-4" />
            Sign in with {p.display_name}
          </a>
        </Button>
      ))}
    </div>
  );
}
