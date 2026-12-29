import { AppsIcon } from "./icons";
import { actionFor, monogram, openable, statusNote, type Action, type PickerApp } from "./model";

export type OpenHandler = (e: MouseEvent, a: PickerApp & { url: string }) => void;

export interface RowControls {
  /** The action in flight for this row, if any. */
  pending?: Action;
  /** Whether the row is asking "Stop <name>?". */
  confirming: boolean;
  onAction: (a: PickerApp, action: Action) => void;
  onAskStop: (a: PickerApp) => void;
  onCancelStop: () => void;
}

/**
 * One application: logo + name (+ status note), then a play/stop control.
 * A running app's logo and name are a link that opens it in a new tab; a
 * stopped one is greyed out and inert. The control sits outside the link so
 * pressing it never opens the app.
 */
export function AppRow({ app, icon, onOpen, controls }: {
  app: PickerApp;
  icon?: string;
  onOpen: OpenHandler;
  controls: RowControls;
}) {
  const note = controls.pending ? (controls.pending === "start" ? "Starting…" : "Stopping…") : statusNote(app);
  const inner = (
    <>
      <Logo name={app.name} icon={icon} />
      <span class="app-name">{app.name}</span>
      {note && <span class={`app-note ${app.status === "error" ? "error" : "muted"}`}>{note}</span>}
    </>
  );
  return (
    <div class="app-row">
      {openable(app) ? (
        <a class="app-open" href={app.url} target="_blank" rel="noopener noreferrer"
           title={app.project ? `Open ${app.name} (${app.project})` : `Open ${app.name}`}
           onClick={(e) => onOpen(e, app)}>
          {inner}
        </a>
      ) : (
        <div class="app-open inert" aria-disabled="true" title={app.statusMessage || note}>
          {inner}
        </div>
      )}
      <Control app={app} controls={controls} />
    </div>
  );
}

function Control({ app, controls }: { app: PickerApp; controls: RowControls }) {
  if (controls.confirming) {
    return (
      <span class="app-confirm" role="group" aria-label={`Stop ${app.name}?`}>
        <span class="small">Stop?</span>
        <button type="button" class="ghost app-ctl danger" onClick={() => controls.onAction(app, "stop")}
          title={`Stop ${app.name}`} aria-label={`Confirm stop ${app.name}`}>
          <AppsIcon name="stop" title={`Confirm stop ${app.name}`} />
        </button>
        <button type="button" class="ghost app-ctl" onClick={controls.onCancelStop}
          title="Keep it running" aria-label="Cancel">
          <AppsIcon name="cancel" title="Cancel" />
        </button>
      </span>
    );
  }
  const action = actionFor(app);
  if (!action || controls.pending) return <span class="app-ctl placeholder" aria-hidden="true" />;
  if (action === "start") {
    return (
      <button type="button" class="ghost app-ctl" onClick={() => controls.onAction(app, "start")}
        title={`Start ${app.name}`} aria-label={`Start ${app.name}`}>
        <AppsIcon name="play" title={`Start ${app.name}`} />
      </button>
    );
  }
  return (
    <button type="button" class="ghost app-ctl" onClick={() => controls.onAskStop(app)}
      title={`Stop ${app.name}`} aria-label={`Stop ${app.name}`}>
      <AppsIcon name="stop" title={`Stop ${app.name}`} />
    </button>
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
