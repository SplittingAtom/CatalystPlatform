"use client";

import { useCallback, useEffect, useState } from "react";
import { Globe, KeyRound, Plus, RefreshCw, Trash2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, useConfirm, useToast } from "@catalyst/ui";
import {
  createServingKey, getServingKeys, revokeServingKey, rotateServingKey,
  setServingAuthMode,
  type Deployment, type MintedServingKey, type ServingAuthMode, type ServingKey,
} from "@/lib/api";
import { RevealOnceKey } from "@/components/serving/reveal-once-key";

const when = (iso?: string | null): string =>
  iso ? new Date(iso).toLocaleString() : "—";

/**
 * API keys + the auth-mode switcher. Raw key values appear exactly once (mint
 * and rotate) via the reveal-once panel; the list shows prefixes only.
 */
export function KeysSection({ owner, repo, slug, deployment, onChanged }: {
  owner: string;
  repo: string;
  slug: string;
  deployment: Deployment | null;
  /** Auth mode changed — the parent should refetch the model. */
  onChanged: () => void;
}) {
  const toast = useToast();
  const confirm = useConfirm();
  const [keys, setKeys] = useState<ServingKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [minted, setMinted] = useState<MintedServingKey | null>(null);
  const [name, setName] = useState("");
  const [rps, setRps] = useState("");
  const [busy, setBusy] = useState(false);

  // Auth-mode switcher state.
  const [mode, setMode] = useState<ServingAuthMode>(deployment?.auth_mode ?? "api_key");
  const [confirmPublic, setConfirmPublic] = useState(false);
  const [modeError, setModeError] = useState<string | null>(null);
  useEffect(() => { setMode(deployment?.auth_mode ?? "api_key"); }, [deployment?.auth_mode]);

  const load = useCallback(() => {
    getServingKeys(owner, repo, slug)
      .then((r) => { setKeys(r.keys); setError(null); })
      .catch((e) => setError((e as Error).message));
  }, [owner, repo, slug]);
  useEffect(() => { if (deployment) load(); }, [deployment, load]);

  if (!deployment) {
    return (
      <Card>
        <CardHeader>
          <CardTitle as="h2" className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-primary" /> Keys
          </CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            Keys belong to a deployment — deploy a version first.
          </p>
        </CardContent>
      </Card>
    );
  }

  const mint = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const m = await createServingKey(owner, repo, slug, {
        name: name.trim(),
        ...(rps.trim() ? { rps_limit: Number(rps) } : {}),
      });
      setMinted(m);
      setName(""); setRps("");
      toast.success(`Key "${m.name}" minted`);
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  const rotate = async (k: ServingKey) => {
    if (!(await confirm({
      title: `Rotate key "${k.name}"?`,
      description: "The old value stops working immediately; the new value is shown exactly once.",
      confirmLabel: "Rotate key",
      destructive: true,
    }))) return;
    setBusy(true);
    try {
      setMinted(await rotateServingKey(owner, repo, slug, k.id));
      toast.success(`Key "${k.name}" rotated`);
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  const revoke = async (k: ServingKey) => {
    if (!(await confirm({
      title: `Revoke key "${k.name}" (${k.prefix}…)?`,
      description: "Revocation takes effect immediately. Callers using it start failing now.",
      confirmLabel: "Revoke key",
      destructive: true,
    }))) return;
    setBusy(true);
    try {
      await revokeServingKey(owner, repo, slug, k.id);
      toast.success(`Key "${k.name}" revoked`);
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  const applyMode = async () => {
    setBusy(true); setModeError(null);
    try {
      await setServingAuthMode(owner, repo, slug, {
        auth_mode: mode,
        ...(mode === "public" ? { confirm_public: confirmPublic } : {}),
      });
      toast.success(mode === "public" ? "Endpoint is now public" : "Endpoint now requires an API key");
      setConfirmPublic(false);
      onChanged();
    } catch (e) {
      // 403 = the platform gate is off; 400 = confirm_public missing.
      setModeError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <KeyRound className="h-4 w-4 text-primary" /> Keys
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {minted && <RevealOnceKey minted={minted} onDismiss={() => setMinted(null)} />}

        {error && (
          <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error">
            {error}
          </div>
        )}

        {/* Mint */}
        <div className="flex flex-wrap items-end gap-2">
          <label className="block text-sm">
            <span className="block text-muted-foreground mb-1">Key name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} spellCheck={false}
              placeholder="ci-pipeline"
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-44 font-mono" />
          </label>
          <label className="block text-sm">
            <span className="block text-muted-foreground mb-1">RPS limit (optional)</span>
            <input type="number" min={1} value={rps} onChange={(e) => setRps(e.target.value)}
              placeholder="none"
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-28" />
          </label>
          <button onClick={mint} disabled={busy || !name.trim()}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            <Plus className="h-4 w-4" /> Mint key
          </button>
        </div>

        {/* List */}
        {keys === null ? (
          <p className="text-sm text-muted-foreground">Loading keys…</p>
        ) : keys.length === 0 ? (
          <p className="text-sm text-muted-foreground">No keys yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b bg-background/60 text-left text-muted-foreground">
                  <th className="px-3 py-1.5 font-medium">Prefix</th>
                  <th className="px-3 py-1.5 font-medium">Name</th>
                  <th className="px-3 py-1.5 font-medium">RPS</th>
                  <th className="px-3 py-1.5 font-medium">Created</th>
                  <th className="px-3 py-1.5 font-medium">Last used</th>
                  <th className="px-3 py-1.5" />
                </tr>
              </thead>
              <tbody>
                {keys.map((k) => (
                  <tr key={k.id} className="border-b last:border-0">
                    <td className="px-3 py-1.5 font-mono">{k.prefix}…</td>
                    <td className="px-3 py-1.5">
                      {k.name}
                      {k.revoked_at && (
                        <span className="ml-1.5 rounded-full border border-status-error/50 px-1.5 text-[10px] text-status-error">
                          revoked
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-1.5">{k.rps_limit ?? "—"}</td>
                    <td className="px-3 py-1.5 text-muted-foreground">{when(k.created_at)}</td>
                    <td className="px-3 py-1.5 text-muted-foreground">{when(k.last_used_at)}</td>
                    <td className="px-3 py-1.5">
                      {!k.revoked_at && (
                        <span className="flex items-center justify-end gap-1">
                          <button onClick={() => rotate(k)} disabled={busy} title="Rotate — old value dies immediately"
                            className="p-1 rounded hover:bg-secondary disabled:opacity-50">
                            <RefreshCw className="h-3.5 w-3.5" />
                          </button>
                          <button onClick={() => revoke(k)} disabled={busy} title="Revoke — takes effect immediately"
                            className="p-1 rounded text-status-error hover:bg-status-error/10 disabled:opacity-50">
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Auth mode */}
        <div className="rounded-md border p-3 space-y-2">
          <div className="flex items-center gap-2 text-sm font-medium">
            <Globe className="h-4 w-4 text-primary" /> Authentication mode
          </div>
          <div className="flex items-center gap-3 text-sm">
            <label className="flex items-center gap-1.5">
              <input type="radio" name="serving-auth-mode" checked={mode === "api_key"}
                onChange={() => setMode("api_key")} />
              API key
            </label>
            <label className="flex items-center gap-1.5">
              <input type="radio" name="serving-auth-mode" checked={mode === "public"}
                onChange={() => setMode("public")} />
              Public
            </label>
          </div>
          {mode === "public" && (
            <div className="rounded-md border border-status-warning/50 bg-status-warning/5 p-2.5 space-y-1.5 text-xs">
              <p className="text-status-warning">
                Public serving is double-gated: a platform operator must enable the gate, AND a
                workspace admin must confirm here. Anyone with the URL can then call the model.
              </p>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={confirmPublic}
                  onChange={(e) => setConfirmPublic(e.target.checked)} />
                I understand this endpoint becomes publicly reachable without a key.
              </label>
            </div>
          )}
          {modeError && (
            <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-xs text-status-error whitespace-pre-wrap">
              {modeError}
            </div>
          )}
          <button onClick={applyMode}
            disabled={busy || mode === deployment.auth_mode || (mode === "public" && !confirmPublic)}
            title="Requires workspace admin"
            className="rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
            Apply
          </button>
        </div>
      </CardContent>
    </Card>
  );
}
