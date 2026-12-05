"use client";

import { Suspense, useEffect, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { getSupabaseClient } from "@/lib/supabase/client";
import { setAuthToken } from "@/lib/api/client";
import { exchangeSsoCode } from "@/lib/api/sso";
import { safeReturnTo } from "@/lib/sso";

const FAILURE_URL = "/login?sso_error=token_invalid";

function SsoCompleteInner() {
  const searchParams = useSearchParams();
  const code = searchParams.get("code");
  const started = useRef(false); // the code is single-use: never exchange twice

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const run = async () => {
      const supabase = getSupabaseClient();
      if (!code || !supabase) {
        window.location.replace(FAILURE_URL);
        return;
      }
      try {
        const session = await exchangeSsoCode(code);
        const { data, error } = await supabase.auth.setSession({
          access_token: session.access_token,
          refresh_token: session.refresh_token,
        });
        if (error || !data.session) throw new Error("setSession failed");
        // Same as password login: global token + shared catalyst_token cookie.
        setAuthToken(data.session.access_token);
        // Full navigation so AuthProvider re-initializes from the stored session.
        window.location.replace(safeReturnTo(session.return_to));
      } catch {
        window.location.replace(FAILURE_URL);
      }
    };
    run();
  }, [code]);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 text-muted-foreground">
      <Loader2 className="h-8 w-8 animate-spin" />
      <p className="text-sm">Completing sign-in...</p>
    </div>
  );
}

export default function SsoCompletePage() {
  return (
    <Suspense>
      <SsoCompleteInner />
    </Suspense>
  );
}
