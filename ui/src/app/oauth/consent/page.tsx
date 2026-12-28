"use client";

/**
 * MCP sign-in consent page (docs/specs/mcp-sign-in.md, CAT-356).
 *
 * The API's /oauth/authorize sends the browser here with ?request=<id>. A
 * person without a session goes through the ordinary login page (password or
 * single sign-on) and comes back to the same request. The page then shows who
 * is asking, where the person will be sent back to, which server it wants to
 * reach and what access it asks for, and posts the decision. Consent given
 * earlier for the same application, server and access is not asked again.
 */

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, ArrowRight, Loader2, Shield, ShieldAlert, ShieldCheck } from "lucide-react";

import { useAuth } from "@/components/auth/auth-provider";
import { CatalystLogo } from "@/components/catalyst-logo";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { decideConsent, getConsentRequest } from "@/lib/api/oauth";
import {
  clientIdentity,
  consentError,
  loginUrlFor,
  newScopes,
  returnDestination,
  scopeLines,
  validRequestId,
  type ConsentError,
} from "@/lib/oauth-consent";
import type { OAuthConsentRequest, OAuthDecision } from "@/types/oauth";

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-4">
      <Card className="w-full max-w-lg">
        <CardHeader className="space-y-1 text-center">
          <div className="mb-2 flex justify-center">
            <div className="flex items-center gap-2">
              <CatalystLogo className="h-7 w-7 text-primary" />
              <span className="text-xl font-bold">Catalyst</span>
            </div>
          </div>
        </CardHeader>
        {children}
      </Card>
    </div>
  );
}

function Busy({ label }: { label: string }) {
  return (
    <Shell>
      <CardContent className="flex flex-col items-center gap-3 pb-8" role="status" aria-live="polite">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        <p className="text-sm text-muted-foreground">{label}</p>
      </CardContent>
    </Shell>
  );
}

function Problem({ error, requestId }: { error: ConsentError; requestId: string | null }) {
  const router = useRouter();
  return (
    <Shell>
      <CardContent className="space-y-4 pb-8">
        <Alert variant="destructive" data-testid="consent-error" data-code={error.code}>
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error.message}</AlertDescription>
        </Alert>
        {error.code === "session_required" && requestId ? (
          <Button className="w-full" onClick={() => router.replace(loginUrlFor(requestId))}>
            Sign in again
          </Button>
        ) : (
          <p className="text-center text-sm text-muted-foreground">You can close this window.</p>
        )}
      </CardContent>
    </Shell>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[8.5rem_1fr] gap-3 py-2.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

function ConsentPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestId = validRequestId(searchParams.get("request"));
  const { user, isLoading, authEnabled, logout } = useAuth();

  const [request, setRequest] = useState<OAuthConsentRequest | null>(null);
  const [error, setError] = useState<ConsentError | null>(null);
  const [deciding, setDeciding] = useState<OAuthDecision | null>(null);
  const [leaving, setLeaving] = useState(false);
  const decided = useRef(false);

  // No session: through the ordinary login page and back to this request.
  useEffect(() => {
    if (!requestId || isLoading || !authEnabled || user) return;
    router.replace(loginUrlFor(requestId));
  }, [requestId, isLoading, authEnabled, user, router]);

  const decide = useCallback(
    async (decision: OAuthDecision) => {
      if (!requestId || decided.current) return;
      decided.current = true; // a request can be decided once
      setDeciding(decision);
      const result = await decideConsent(requestId, decision);
      if (!result.ok) {
        // "consent_required" on continue only means the earlier consent no
        // longer covers this request: fall back to asking.
        decided.current = false;
        setDeciding(null);
        if (decision === "continue" && result.error.code === "consent_required") {
          setRequest((current) => (current ? { ...current, consent_required: true } : current));
        } else {
          setError(result.error);
        }
        return;
      }
      setLeaving(true);
      window.location.assign(result.data);
    },
    [requestId],
  );

  useEffect(() => {
    if (!requestId || isLoading || !user) return;
    let cancelled = false;
    getConsentRequest(requestId).then((result) => {
      if (cancelled) return;
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setRequest(result.data);
      // Consent given earlier covers this request: no second question.
      if (!result.data.consent_required) void decide("continue");
    });
    return () => {
      cancelled = true;
    };
  }, [requestId, isLoading, user, decide]);

  if (!requestId) return <Problem error={consentError(JSON.stringify({ detail: { code: "invalid_request" } }))} requestId={null} />;
  if (error) return <Problem error={error} requestId={requestId} />;
  if (isLoading) return <Busy label="Checking your session…" />;
  if (!authEnabled) return <Problem error={consentError(JSON.stringify({ detail: { code: "disabled" } }))} requestId={null} />;
  if (!user) return <Busy label="Taking you to sign in…" />;
  if (!request) return <Busy label="Loading the request…" />;
  if (leaving || !request.consent_required) return <Busy label="Returning you to the application…" />;

  const identity = clientIdentity(request);
  const added = newScopes(request);
  const widening = request.already_granted.length > 0;

  return (
    <Shell>
      <CardHeader className="pt-0 text-center">
        <CardTitle className="text-xl">Allow this application to connect?</CardTitle>
        <CardDescription>
          It wants to use <span className="font-medium text-foreground">{request.resource.name}</span> as you.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div
          className="rounded-md border p-3"
          data-testid="consent-client"
          data-verified={identity.verified ? "true" : "false"}
          data-trust={identity.trust}
        >
          <div className="flex items-start gap-2.5">
            {identity.trust === "verified" ? (
              <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden />
            ) : identity.trust === "administrator" ? (
              <Shield className="mt-0.5 h-5 w-5 shrink-0 text-muted-foreground" aria-hidden />
            ) : (
              <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-destructive" aria-hidden />
            )}
            <div className="min-w-0">
              <p
                className={`break-words text-base font-semibold ${identity.verified ? "font-mono" : ""}`}
                data-testid="consent-client-identity"
              >
                {identity.heading}
              </p>
              <p className="text-xs text-muted-foreground">{identity.note}</p>
            </div>
          </div>
        </div>

        <dl className="divide-y rounded-md border px-3">
          {identity.address && (
            <Row label="Verified address">
              <span className="font-mono text-xs" data-testid="consent-client-address">
                {identity.address}
              </span>
            </Row>
          )}
          <Row label="Calls itself">
            <span data-testid="consent-client-name">{identity.claimedName ?? "No name given"}</span>
            <span className="block text-xs text-muted-foreground">Chosen by the application, not checked.</span>
          </Row>
          <Row label="Sends you back to">
            <span className="font-mono text-xs" data-testid="consent-redirect">
              {returnDestination(request)}
            </span>
          </Row>
          <Row label="Connects to">
            <span data-testid="consent-resource">{request.resource.name}</span>
            <span className="block break-all font-mono text-xs text-muted-foreground">{request.resource.address}</span>
          </Row>
          <Row label="Access">
            <ul className="space-y-1.5" data-testid="consent-scope">
              {scopeLines(request.scope).map((line) => (
                <li key={line.scope} data-scope={line.scope}>
                  <span className="font-medium">{line.title}</span>
                  {widening && added.includes(line.scope) && (
                    <span className="ml-2 rounded bg-primary/10 px-1.5 py-0.5 text-xs text-primary">New</span>
                  )}
                  <span className="block text-xs text-muted-foreground">{line.detail}</span>
                </li>
              ))}
            </ul>
          </Row>
          <Row label="Signed in as">
            <span data-testid="consent-user">{user.email}</span>
            <button
              type="button"
              className="ml-2 text-xs text-primary underline-offset-2 hover:underline"
              onClick={() => void logout()}
              disabled={deciding !== null}
            >
              Use another account
            </button>
          </Row>
        </dl>

        <p className="text-xs text-muted-foreground">
          {widening
            ? "You allowed this application before. It now asks for more access. "
            : ""}
          The application acts with your own access, never with more, and never with administrator rights over users.
          You can disconnect it at any time.
        </p>
      </CardContent>
      <CardFooter className="flex gap-3">
        <Button
          variant="outline"
          className="flex-1"
          disabled={deciding !== null}
          onClick={() => void decide("deny")}
          data-testid="consent-deny"
        >
          {deciding === "deny" ? <Loader2 className="h-4 w-4 animate-spin" /> : "Decline"}
        </Button>
        <Button
          className="flex-1"
          disabled={deciding !== null}
          onClick={() => void decide("approve")}
          data-testid="consent-approve"
        >
          {deciding === "approve" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <>
              Allow <ArrowRight className="ml-1 h-4 w-4" />
            </>
          )}
        </Button>
      </CardFooter>
    </Shell>
  );
}

export default function OAuthConsentPage() {
  return (
    <Suspense fallback={<Busy label="Loading…" />}>
      <ConsentPageInner />
    </Suspense>
  );
}
