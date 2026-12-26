"use client";

import { Suspense, useState, useEffect, useCallback } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/components/auth/auth-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Loader2, AlertCircle, Link2 } from "lucide-react";
import { CatalystLogo } from "@/components/catalyst-logo";
import { SsoSignInButtons } from "@/components/sso/sso-sign-in-buttons";
import { Checkbox } from "@/components/ui/checkbox";
import { setPendingSsoLinkConfirm } from "@/lib/supabase/client";
import { discardSsoLinkIntent, getSsoLinkIntent } from "@/lib/api/sso";
import {
  isAbsoluteUrl,
  safeReturnTo,
  ssoErrorMessage,
  ssoLinkBanner,
} from "@/lib/sso";
import type { SsoLinkIntent } from "@/types/sso";

function LoginPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const rawReturnTo = searchParams.get("returnTo");
  const returnTo = safeReturnTo(rawReturnTo);
  const ssoError = ssoErrorMessage(searchParams.get("sso_error"));
  // sso_link=1 is only a flag: the link token is an HttpOnly cookie on the API host.
  const ssoLinkPending = searchParams.get("sso_link") === "1";
  const { user, isLoading, authEnabled, login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [linkIntent, setLinkIntent] = useState<SsoLinkIntent | null>(null);
  const [linkConfirmed, setLinkConfirmed] = useState(false);

  useEffect(() => {
    if (!ssoLinkPending) return;
    let cancelled = false;
    getSsoLinkIntent().then((intent) => {
      if (cancelled) return;
      setLinkIntent(intent);
      if (intent) setEmail((current) => current || intent.email);
    });
    return () => {
      cancelled = true;
    };
  }, [ssoLinkPending]);

  const cancelLink = async () => {
    await discardSsoLinkIntent();
    setLinkIntent(null);
    setLinkConfirmed(false);
  };

  const navigateAfterLogin = useCallback(() => {
    // Foundry passes an absolute URL: needs a full navigation off this origin.
    if (isAbsoluteUrl(returnTo)) {
      window.location.assign(returnTo);
    } else {
      router.push(returnTo);
    }
  }, [returnTo, router]);

  // Redirect if already logged in or auth is disabled
  useEffect(() => {
    if (!isLoading && (user || !authEnabled)) {
      navigateAfterLogin();
    }
  }, [user, isLoading, authEnabled, navigateAfterLogin]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setIsSubmitting(true);

    try {
      setPendingSsoLinkConfirm(Boolean(linkIntent) && linkConfirmed);
      const result = await login(email, password);
      if (result.error) {
        setError(result.error);
      } else {
        navigateAfterLogin();
      }
    } catch {
      setError("An unexpected error occurred. Please try again.");
    } finally {
      setIsSubmitting(false);
    }
  };

  // Show loading while checking auth status
  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  // If auth is disabled or user is logged in, don't show login page
  if (!authEnabled || user) {
    return null;
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-4">
      <Card className="w-full max-w-md">
        <CardHeader className="space-y-1 text-center">
          <div className="flex justify-center mb-4">
            <div className="flex items-center gap-2">
              <CatalystLogo className="h-8 w-8 text-primary" />
              <span className="text-2xl font-bold">Catalyst</span>
            </div>
          </div>
          <CardTitle className="text-2xl">Sign in</CardTitle>
          <CardDescription>
            Enter your email and password to access the platform
          </CardDescription>
        </CardHeader>
        <form onSubmit={handleSubmit}>
          <CardContent className="space-y-4">
            {linkIntent && (
              <Alert>
                <Link2 className="h-4 w-4" />
                <AlertDescription className="space-y-3">
                  <p>{ssoLinkBanner(linkIntent)}</p>
                  <div className="flex items-start gap-2">
                    <Checkbox
                      id="sso-link-confirm"
                      checked={linkConfirmed}
                      onCheckedChange={(value) => setLinkConfirmed(value === true)}
                      disabled={isSubmitting}
                    />
                    <Label htmlFor="sso-link-confirm" className="text-sm font-normal leading-snug">
                      Link {linkIntent.provider_name} account <strong>{linkIntent.email}</strong> to my
                      Catalyst account
                    </Label>
                  </div>
                  <button
                    type="button"
                    className="text-xs underline text-muted-foreground"
                    onClick={cancelLink}
                    disabled={isSubmitting}
                  >
                    Don&apos;t link
                  </button>
                </AlertDescription>
              </Alert>
            )}
            {ssoError && !error && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{ssoError}</AlertDescription>
              </Alert>
            )}
            {error && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
            <div className="space-y-2">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                autoComplete="email"
                disabled={isSubmitting}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                placeholder="Enter your password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoComplete="current-password"
                disabled={isSubmitting}
              />
            </div>
          </CardContent>
          <CardFooter>
            <Button
              type="submit"
              className="w-full"
              disabled={isSubmitting || !email || !password}
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  Signing in...
                </>
              ) : (
                "Sign in"
              )}
            </Button>
          </CardFooter>
        </form>
        <SsoSignInButtons returnTo={rawReturnTo} />
      </Card>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </div>
      }
    >
      <LoginPageInner />
    </Suspense>
  );
}
