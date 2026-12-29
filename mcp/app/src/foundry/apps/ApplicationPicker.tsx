import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { FoundryBridge } from "../bridge";
import { AppRow, type OpenHandler } from "./AppRow";
import { AppsIcon } from "./icons";
import {
  ICONS_TOOL, PICKER_TOOL, START_TOOL, STOP_TOOL, iconsOf, isTransitional, lifecycleOf, mergeIcons, openable, openedOf,
  withStatus, type Action, type Opened, type PickerApp,
} from "./model";

interface Props {
  bridge: FoundryBridge;
  /** open_application_picker's result; null until it arrives. */
  opened: Opened | null;
}

type Status = { text: string; error: boolean } | null;

/** How often the list is re-read while an app is starting or stopping. */
export const SETTLE_POLL_MS = 3000;
/** Re-reads per action before giving up (about three minutes). */
export const SETTLE_MAX_POLLS = 60;

/**
 * Application Picker (CAT-250): every Foundry application the caller can see,
 * as logo + name. A running app is a link that opens it in a new tab (through
 * ui/open-link when the host offers it, else the anchor's target=_blank); a
 * stopped one is greyed out. Each row has a play/stop control that calls
 * start_runtime / stop_runtime (a stop is confirmed inline first); the list is
 * then re-read every few seconds until the app settles. Icons arrive in one
 * get_app_icons call after each list that has running apps.
 */
export function ApplicationPicker({ bridge, opened: initial }: Props) {
  const [opened, setOpened] = useState<Opened | null>(initial);
  const [icons, setIcons] = useState<Map<string, string>>(new Map());
  const [status, setStatus] = useState<Status>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [pending, setPending] = useState<Record<string, Action>>({});
  const [confirming, setConfirming] = useState<string | null>(null);

  const mounted = useRef(true);
  // Only the latest icon request may land: an older answer must not overwrite a newer one.
  const iconsSeq = useRef(0);
  // Only the latest list may land; an action bumps it too, so a poll that began
  // before a start/stop never puts the old status back.
  const listSeq = useRef(0);
  const polls = useRef(0);

  useEffect(() => () => { mounted.current = false; }, []);

  const loadIcons = useCallback(async () => {
    const seq = ++iconsSeq.current;
    const r = await bridge.callTool<unknown>(ICONS_TOOL, {});
    if (r.ok && seq === iconsSeq.current && mounted.current) setIcons((old) => mergeIcons(old, iconsOf(r.value)));
  }, [bridge]);

  useEffect(() => {
    setOpened(initial);
    if (initial && initial.apps.some(openable)) void loadIcons();
  }, [initial, loadIcons]);

  /** Re-reads the list; `quiet` (settle polls) shows no spinner and keeps the status line. */
  const reload = useCallback(async (quiet: boolean) => {
    const seq = ++listSeq.current;
    if (!quiet) {
      setRefreshing(true);
      setStatus(null);
    }
    const r = await bridge.callTool<unknown>(PICKER_TOOL, {});
    if (!mounted.current || seq !== listSeq.current) return;
    if (!quiet) setRefreshing(false);
    const next = r.ok ? openedOf(r.value) : null;
    if (!next) {
      if (!quiet) setStatus({ text: r.ok ? "The server sent a result this app cannot read." : r.error, error: true });
      return;
    }
    setOpened(next);
    if (next.apps.some(openable)) void loadIcons();
  }, [bridge, loadIcons]);

  // While any app is starting or stopping, re-read the list until it settles.
  useEffect(() => {
    if (!opened || !opened.apps.some(isTransitional) || polls.current >= SETTLE_MAX_POLLS) return;
    const t = setTimeout(() => {
      polls.current += 1;
      void reload(true);
    }, SETTLE_POLL_MS);
    return () => clearTimeout(t);
  }, [opened, reload]);

  const act = useCallback(async (a: PickerApp, action: Action) => {
    if (pending[a.id] || !a.workspaceRef) return;
    setConfirming(null);
    setPending((p) => ({ ...p, [a.id]: action }));
    listSeq.current += 1;
    const base = { workspace_ref: a.workspaceRef, runtime_id: a.id };
    const tool = action === "start" ? START_TOOL : STOP_TOOL;
    const r = await bridge.callTool<unknown>(tool, action === "start" ? base : { ...base, confirm_self: true });
    if (!mounted.current) return;
    setPending(({ [a.id]: _done, ...rest }) => rest);
    if (!r.ok) {
      setStatus({ text: `Could not ${action} ${a.name}: ${r.error}`, error: true });
      return;
    }
    const next = lifecycleOf(r.value, a.id);
    if (!next) {
      setStatus({ text: `${tool} returned a result this app cannot read.`, error: true });
      return;
    }
    setStatus({ text: action === "start" ? `Starting ${a.name}` : `Stopping ${a.name}`, error: false });
    polls.current = 0;
    setOpened((o) => (o ? { ...o, apps: withStatus(o.apps, a.id, next) } : o));
    // A status that is already final (e.g. compute answered "stopped") still gets one re-read.
    if (!isTransitional({ ...a, ...next })) setTimeout(() => void reload(true), SETTLE_POLL_MS);
  }, [bridge, pending, reload]);

  const open: OpenHandler = useCallback(
    async (event: MouseEvent, a: PickerApp & { url: string }) => {
      if (!bridge.canOpenLinks()) {
        setStatus({ text: `Opening ${a.name} in a new tab`, error: false });
        return; // the anchor's own target=_blank does it
      }
      event.preventDefault();
      try {
        await bridge.openLink(a.url);
        setStatus({ text: `Opened ${a.name} in a new tab`, error: false });
      } catch (err) {
        const why = err instanceof Error ? err.message : "The host did not open the link.";
        setStatus({ text: `${why} ${a.name} is at ${a.url}`, error: true });
      }
    },
    [bridge],
  );

  return (
    <div class="explorer app-picker">
      <header class="bar">
        <span class="wordmark">Foundry · Applications</span>
        <span class="muted small" style="flex:1">Click an application to open it in a new tab</span>
        <button type="button" class="ghost" onClick={() => void reload(false)} disabled={refreshing} title="Refresh" aria-label="Refresh">
          <AppsIcon name="refresh" title="Refresh" />
        </button>
      </header>
      {status && <p class={`status ${status.error ? "error" : "muted"}`} role="status">{status.text}</p>}
      {opened === null ? (
        <p class="muted pad">Loading applications…</p>
      ) : (
        <>
          {opened.failed > 0 && (
            <p class="error pad" role="alert">{opened.failed} workspace(s) could not be listed; their applications are missing.</p>
          )}
          {opened.apps.length === 0 ? (
            <p class="muted pad">{opened.reason ?? "No applications are deployed in your workspaces."}</p>
          ) : (
            <ul class="app-list" aria-label="Applications">
              {opened.apps.map((a) => (
                <li key={a.id}>
                  <AppRow app={a} icon={icons.get(a.id)} onOpen={open} controls={{
                    pending: pending[a.id],
                    confirming: confirming === a.id,
                    onAction: (app, action) => void act(app, action),
                    onAskStop: (app) => setConfirming(app.id),
                    onCancelStop: () => setConfirming(null),
                  }} />
                </li>
              ))}
            </ul>
          )}
          {opened.truncated && <p class="muted small pad">Not every application is shown.</p>}
        </>
      )}
    </div>
  );
}
