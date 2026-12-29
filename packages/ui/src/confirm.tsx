"use client";

import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from "react";
import type { FormEvent, ReactNode } from "react";
import { Field } from "@base-ui/react/field";
import {
  AlertDialog, AlertDialogContent, Dialog, DialogClose, DialogContent, DialogDescription,
  DialogFooter, DialogTitle,
} from "./dialog";
import { cn } from "./lib/cn";

/**
 * Themed, promise-based replacements for `window.confirm` / `window.prompt`:
 *
 *   const confirm = useConfirm();
 *   if (!(await confirm({ title: "Delete it?", confirmLabel: "Delete", destructive: true }))) return;
 *
 * Unlike the browser versions these do not block the page, so take the values
 * you act on before awaiting. A request is cancelled when the component that
 * asked unmounts, or when another request replaces it. CAT-380.
 */
export interface ConfirmOptions {
  /** The question, e.g. `Delete project "x"?`. */
  title: string;
  /** What happens if the user goes ahead. */
  description?: ReactNode;
  /** Names the action ("Delete project"), never "OK". */
  confirmLabel: string;
  cancelLabel?: string;
  /** Data loss or an outage: red action button, and focus starts on Cancel. */
  destructive?: boolean;
}

export interface PromptOptions {
  title: string;
  description?: ReactNode;
  /** Label of the text field. */
  label: string;
  /** Rules or format, shown under the field. */
  hint?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel: string;
  cancelLabel?: string;
  /** Returns what is wrong with the value, or null when it is fine. */
  validate?: (value: string) => string | null;
}

export type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;
/** Resolves to the trimmed text, or null when cancelled. */
export type PromptFn = (options: PromptOptions) => Promise<string | null>;

type Request =
  | { id: number; kind: "confirm"; options: ConfirmOptions; resolve: (ok: boolean) => void }
  | { id: number; kind: "prompt"; options: PromptOptions; resolve: (value: string | null) => void };

interface DialogApi {
  confirm: (options: ConfirmOptions) => { id: number; result: Promise<boolean> };
  prompt: (options: PromptOptions) => { id: number; result: Promise<string | null> };
  cancel: (id: number) => void;
  /** Whether a question is open, or was closed by this very event. */
  owns: (event: Event) => boolean;
}

const ConfirmCtx = createContext<DialogApi | null>(null);

const BUTTON =
  "inline-flex h-9 items-center justify-center rounded-md px-4 text-sm font-medium outline-none transition-[background-color,border-color,opacity] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card";
const CANCEL = cn(BUTTON, "border border-border bg-transparent hover:bg-accent hover:text-accent-foreground");
const PRIMARY = cn(BUTTON, "bg-primary text-primary-foreground hover:opacity-90");
// The dark themes use a light red, where white text would be hard to read.
const DESTRUCTIVE = cn(
  BUTTON,
  "bg-destructive text-white hover:opacity-90 dark:text-background tokyo-night:text-background"
);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  // The request stays after `open` turns false so its text survives the exit transition.
  const [request, setRequest] = useState<Request | null>(null);
  const [open, setOpen] = useState(false);
  const pending = useRef<Request | null>(null);
  const seq = useRef(0);
  const closedBy = useRef<Event | null>(null);

  const cancelPending = useCallback(() => {
    const req = pending.current;
    pending.current = null;
    if (req?.kind === "confirm") req.resolve(false);
    if (req?.kind === "prompt") req.resolve(null);
  }, []);

  const api = useMemo<DialogApi>(() => {
    const show = (req: Request) => {
      cancelPending();
      pending.current = req;
      setRequest(req);
      setOpen(true);
    };
    return {
      confirm: (options) => {
        const id = ++seq.current;
        return { id, result: new Promise((resolve) => show({ id, kind: "confirm", options, resolve })) };
      },
      prompt: (options) => {
        const id = ++seq.current;
        return { id, result: new Promise((resolve) => show({ id, kind: "prompt", options, resolve })) };
      },
      cancel: (id) => {
        if (pending.current?.id !== id) return;
        cancelPending();
        setOpen(false);
      },
      owns: (event) => pending.current !== null || closedBy.current === event,
    };
  }, [cancelPending]);

  const onOpenChange = (next: boolean, details: { event: Event }) => {
    if (next) return;
    closedBy.current = details.event;
    cancelPending();
    setOpen(false);
  };

  const accept = (value: string) => {
    const req = pending.current;
    pending.current = null;
    if (req?.kind === "confirm") req.resolve(true);
    if (req?.kind === "prompt") req.resolve(value);
    setOpen(false);
  };

  return (
    <ConfirmCtx.Provider value={api}>
      {children}
      <AlertDialog open={open && request?.kind === "confirm"} onOpenChange={onOpenChange}>
        {request?.kind === "confirm" && (
          <ConfirmBody key={request.id} options={request.options} onAccept={() => accept("")} />
        )}
      </AlertDialog>
      {/* An outside click must not throw away what the user typed. */}
      <Dialog open={open && request?.kind === "prompt"} onOpenChange={onOpenChange} disablePointerDismissal>
        {request?.kind === "prompt" && (
          <PromptBody key={request.id} options={request.options} onAccept={accept} />
        )}
      </Dialog>
    </ConfirmCtx.Provider>
  );
}

function ConfirmBody({ options, onAccept }: { options: ConfirmOptions; onAccept: () => void }) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const acceptRef = useRef<HTMLButtonElement>(null);
  return (
    <AlertDialogContent initialFocus={options.destructive ? cancelRef : acceptRef}>
      <DialogTitle>{options.title}</DialogTitle>
      {options.description && <DialogDescription>{options.description}</DialogDescription>}
      <DialogFooter>
        <DialogClose ref={cancelRef} className={CANCEL}>{options.cancelLabel ?? "Cancel"}</DialogClose>
        <button ref={acceptRef} type="button" onClick={onAccept}
          className={options.destructive ? DESTRUCTIVE : PRIMARY}>
          {options.confirmLabel}
        </button>
      </DialogFooter>
    </AlertDialogContent>
  );
}

function PromptBody({ options, onAccept }: { options: PromptOptions; onAccept: (value: string) => void }) {
  const [value, setValue] = useState(options.defaultValue ?? "");
  const [submitted, setSubmitted] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const check = (v: string) => options.validate?.(v.trim()) ?? null;
  // Say nothing until the first submit, then follow the typing.
  const error = submitted ? check(value) : null;

  // Preselect a suggested value, as window.prompt does, so typing replaces it.
  const preselected = useRef(false);
  const onFocus = () => {
    if (preselected.current) return;
    preselected.current = true;
    inputRef.current?.select();
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    // React bubbles submit through portals: keep it from any form around the caller.
    e.stopPropagation();
    if (check(value)) {
      setSubmitted(true);
      inputRef.current?.focus();
      return;
    }
    onAccept(value.trim());
  };

  return (
    <DialogContent initialFocus={inputRef}>
      <DialogTitle>{options.title}</DialogTitle>
      {options.description && <DialogDescription>{options.description}</DialogDescription>}
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
        <Field.Root invalid={error !== null} className="flex flex-col gap-1.5">
          <Field.Label className="text-sm font-medium">{options.label}</Field.Label>
          <Field.Control ref={inputRef} value={value} onValueChange={(v) => setValue(String(v))}
            onFocus={onFocus}
            placeholder={options.placeholder} autoComplete="off" spellCheck={false}
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 data-[invalid]:border-destructive" />
          {options.hint && (
            <Field.Description className="text-xs text-muted-foreground">{options.hint}</Field.Description>
          )}
          <Field.Error match={error !== null} className="text-xs text-destructive">{error}</Field.Error>
        </Field.Root>
        <DialogFooter>
          <DialogClose className={CANCEL}>{options.cancelLabel ?? "Cancel"}</DialogClose>
          <button type="submit" className={PRIMARY}>{options.confirmLabel}</button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}

/** For Modal: true while a question sits on top, so a key press is not for the modal. */
export function useQuestionOwnsEvent(): (event: Event) => boolean {
  const api = useContext(ConfirmCtx);
  return useCallback((event) => api?.owns(event) ?? false, [api]);
}

/** Cancels this component's open request when it unmounts (e.g. on navigation). */
function useDialogApi(hook: string) {
  const api = useContext(ConfirmCtx);
  if (!api) throw new Error(`${hook} needs a <ConfirmProvider> above it`);
  const last = useRef<number | null>(null);
  useEffect(() => () => { if (last.current !== null) api.cancel(last.current); }, [api]);
  return { api, last };
}

export function useConfirm(): ConfirmFn {
  const { api, last } = useDialogApi("useConfirm");
  return useCallback((options) => {
    const { id, result } = api.confirm(options);
    last.current = id;
    return result;
  }, [api, last]);
}

export function usePrompt(): PromptFn {
  const { api, last } = useDialogApi("usePrompt");
  return useCallback((options) => {
    const { id, result } = api.prompt(options);
    last.current = id;
    return result;
  }, [api, last]);
}
