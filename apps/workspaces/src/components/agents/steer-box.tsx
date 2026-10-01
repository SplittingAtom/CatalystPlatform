"use client";

import { useState } from "react";
import { Navigation } from "lucide-react";

/** While a turn runs the composer is parked; a steer note is queued to the agent mid-turn. */
export function SteerBox({ onSteer }: { onSteer: (message: string) => Promise<void> }) {
  const [draft, setDraft] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "queued" | "error">("idle");
  const submit = async () => {
    const text = draft.trim();
    if (!text) return;
    setState("sending");
    try {
      await onSteer(text);
      setDraft("");
      setState("queued");
    } catch (e) {
      console.warn("steer not delivered:", e);
      setState("error");
    }
  };
  return (
    <form className="mt-2 flex items-center gap-2 text-xs" onSubmit={(e) => { e.preventDefault(); void submit(); }} data-testid="steer">
      <Navigation className="h-3.5 w-3.5 text-muted-foreground" />
      <input
        aria-label="Steer the running turn"
        className="w-full rounded-md border bg-card px-2 py-1 outline-none"
        placeholder="Steer the agent mid-turn…"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        disabled={state === "sending"}
      />
      <button type="submit" disabled={state === "sending" || !draft.trim()} className="rounded-md border px-2 py-1 disabled:opacity-50">Steer</button>
      {state === "queued" && <span className="text-muted-foreground">queued</span>}
      {state === "error" && <span className="text-status-error">not delivered</span>}
    </form>
  );
}
