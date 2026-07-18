"use client";

import { createContext, useCallback, useContext, useState } from "react";
import type { ReactNode } from "react";

type ToastKind = "success" | "error" | "info";
interface Toast { id: number; kind: ToastKind; message: string; }
interface ToastApi {
  toast: (message: string, kind?: ToastKind) => void;
  success: (message: string) => void;
  error: (message: string) => void;
}

const ToastCtx = createContext<ToastApi | null>(null);

/** Shared toast primitive for the Catalyst apps — themed by design tokens. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  let seq = 0;

  const push = useCallback((message: string, kind: ToastKind = "info") => {
    const id = Date.now() + seq++;
    setToasts((t) => [...t, { id, kind, message }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4500);
  }, []);

  const api: ToastApi = {
    toast: push,
    success: (m) => push(m, "success"),
    error: (m) => push(m, "error"),
  };

  const color: Record<ToastKind, string> = {
    success: "border-status-success/50 bg-status-success/10 text-status-success",
    error: "border-status-error/50 bg-status-error/10 text-status-error",
    info: "border-border bg-card text-foreground",
  };

  return (
    <ToastCtx.Provider value={api}>
      {children}
      <div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 max-w-sm">
        {toasts.map((t) => (
          <div key={t.id}
            onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}
            className={`glow-hover cursor-pointer rounded-lg border px-4 py-2 text-sm shadow-lg ${color[t.kind]}`}>
            {t.message}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

/** Access the toast API. Returns a no-op fallback if no provider is mounted. */
export function useToast(): ToastApi {
  const ctx = useContext(ToastCtx);
  return ctx ?? { toast: () => {}, success: () => {}, error: () => {} };
}
