import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { FoundryBridge } from "../bridge";
import { FoundryIcon as Icon } from "../icons";
import { ICONS_TOOL, PICKER_TOOL, iconsOf, monogram, openable, openedOf, statusNote, type Opened, type PickerApp } from "./model";

interface Props {
  bridge: FoundryBridge;
  /** open_application_picker's result; null until it arrives. */
  opened: Opened | null;
}

type Status = { text: string; error: boolean } | null;

/**
 * Application Picker (CAT-250): every Foundry application the caller can see,
 * as logo + name. Clicking a ready application opens it in a new tab through
 * ui/open-link when the host offers it; otherwise the row is a plain
 * target=_blank link and the browser opens it (the host's sandbox has to
 * allow popups). Icons arrive in one get_app_icons call after the list.
 */
export function ApplicationPicker({ bridge, opened: initial }: Props) {
  const [opened, setOpened] = useState<Opened | null>(initial);
  const [icons, setIcons] = useState<Map<string, string>>(new Map());
  const [status, setStatus] = useState<Status>(null);
  const [refreshing, setRefreshing] = useState(false);

  // Only the latest icon request may land: an older answer (initial load vs.
  // a refresh) must not overwrite a newer one.
  const iconsSeq = useRef(0);
  const loadIcons = useCallback(async () => {
    const seq = ++iconsSeq.current;
    const r = await bridge.callTool<unknown>(ICONS_TOOL, {});
    if (r.ok && seq === iconsSeq.current) setIcons(iconsOf(r.value)); // a failure keeps the monograms
  }, [bridge]);

  useEffect(() => {
    setOpened(initial);
    if (initial && initial.apps.some(openable)) void loadIcons();
  }, [initial, loadIcons]);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    setStatus(null);
    const r = await bridge.callTool<unknown>(PICKER_TOOL, {});
    setRefreshing(false);
    const next = r.ok ? openedOf(r.value) : null;
    if (!next) {
      setStatus({ text: r.ok ? "The server sent a result this app cannot read." : r.error, error: true });
      return;
    }
    setOpened(next);
    if (next.apps.some(openable)) void loadIcons();
  }, [bridge, loadIcons]);

  const open = useCallback(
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
        <button type="button" class="ghost" onClick={refresh} disabled={refreshing} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {status && <p class={`status ${status.error ? "error" : "muted"}`} role="status">{status.text}</p>}
      <Body opened={opened} icons={icons} onOpen={open} />
    </div>
  );
}

function Body({ opened, icons, onOpen }: {
  opened: Opened | null;
  icons: Map<string, string>;
  onOpen: (e: MouseEvent, a: PickerApp & { url: string }) => void;
}) {
  if (opened === null) return <p class="muted pad">Loading applications…</p>;
  return (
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
              <AppRow app={a} icon={icons.get(a.id)} onOpen={onOpen} />
            </li>
          ))}
        </ul>
      )}
      {opened.truncated && <p class="muted small pad">Not every application is shown.</p>}
    </>
  );
}

function AppRow({ app, icon, onOpen }: {
  app: PickerApp;
  icon?: string;
  onOpen: (e: MouseEvent, a: PickerApp & { url: string }) => void;
}) {
  const note = statusNote(app);
  const inner = (
    <>
      <Logo name={app.name} icon={icon} />
      <span class="app-name">{app.name}</span>
      {note && <span class={`app-note ${app.status === "error" ? "error" : "muted"}`}>{note}</span>}
    </>
  );
  if (openable(app)) {
    return (
      <a class="app-row" href={app.url} target="_blank" rel="noopener noreferrer"
         title={app.project ? `Open ${app.name} (${app.project})` : `Open ${app.name}`}
         onClick={(e) => onOpen(e, app)}>
        {inner}
      </a>
    );
  }
  return (
    <div class="app-row inert" aria-disabled="true" title={app.statusMessage || note}>
      {inner}
    </div>
  );
}

function Logo({ name, icon }: { name: string; icon?: string }) {
  if (icon) {
    return (
      <span class="app-logo">
        <img src={icon} alt="" width={24} height={24} />
      </span>
    );
  }
  const { initials, color } = monogram(name);
  return (
    <span class="app-logo mono" style={{ backgroundColor: color }} aria-hidden="true">
      {initials}
    </span>
  );
}
