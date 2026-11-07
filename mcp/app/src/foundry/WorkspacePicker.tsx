import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { FoundryBridge } from "./bridge";
import { FoundryIcon as Icon } from "./icons";
import { FOUNDRY_TOOLS, appLinkContent, applicationsOf, foundryContent, foundryText, projectsOf, workspacesOf, type Application, type FoundryTarget, type Workspace } from "./model";
import { updateProject, updateWorkspace, workspaceNodes, type ProjectNode, type WorkspaceNode } from "./tree";

interface Props {
  bridge: FoundryBridge;
  /** Workspaces from open_workspace_picker's tool result; null until it arrives. */
  workspaces: Workspace[] | null;
}

/**
 * Workspace Picker: Foundry workspaces -> projects (repositories) ->
 * applications, lazily loaded (one tools/call per first expansion). A
 * workspace or project name inserts a backticked reference into the chat via
 * ui/message with a resource_link for hosts that render chips. An application
 * with a URL opens in a new browser window via ui/open-link (owner ask
 * 2026-11-07) when the host offers it; a host without ui/open-link (Kobe)
 * gets a clickable link to the app inserted into the chat instead, and the
 * URL is shown. The small "insert" button still inserts the reference, and
 * an application without a URL yet inserts on click. Agents are never listed.
 */
export function WorkspacePicker({ bridge, workspaces }: Props) {
  const [nodes, setNodes] = useState<WorkspaceNode[]>([]);
  const [status, setStatus] = useState<{ text: string; error: boolean } | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const inflight = useRef(new Set<string>());

  useEffect(() => {
    if (workspaces) setNodes(workspaceNodes(workspaces));
  }, [workspaces]);

  const toggleWorkspace = useCallback(
    async (ref: string) => {
      const node = nodes.find((n) => n.workspace.ref === ref);
      if (!node) return;
      setNodes((ns) => updateWorkspace(ns, ref, (w) => ({ ...w, open: !w.open })));
      if (node.open || node.projects.state !== "idle" || inflight.current.has(ref)) return;
      inflight.current.add(ref);
      setNodes((ns) => updateWorkspace(ns, ref, (w) => ({ ...w, projects: { state: "loading" } })));
      const r = await bridge.callTool<unknown>(FOUNDRY_TOOLS.projects, { workspace_ref: ref });
      inflight.current.delete(ref);
      setNodes((ns) =>
        updateWorkspace(ns, ref, (w) => ({
          ...w,
          projects: r.ok
            ? { state: "ready", items: projectsOf(r.value).map((project): ProjectNode => ({ project, open: false, apps: { state: "idle" } })) }
            : { state: "error", error: r.error },
        })),
      );
    },
    [nodes, bridge],
  );

  const toggleProject = useCallback(
    async (workspace: string, project: string) => {
      const w = nodes.find((n) => n.workspace.ref === workspace);
      const node = w?.projects.state === "ready" ? w.projects.items.find((p) => p.project.ref === project) : undefined;
      if (!node) return;
      const key = `${workspace}/${project}`;
      setNodes((all) => updateProject(all, workspace, project, (p) => ({ ...p, open: !p.open })));
      if (node.open || node.apps.state !== "idle" || inflight.current.has(key)) return;
      inflight.current.add(key);
      setNodes((all) => updateProject(all, workspace, project, (p) => ({ ...p, apps: { state: "loading" } })));
      const r = await bridge.callTool<unknown>(FOUNDRY_TOOLS.runtimes, { workspace_ref: workspace, project_ref: project, type: "application" });
      inflight.current.delete(key);
      setNodes((all) =>
        updateProject(all, workspace, project, (p) => ({
          ...p,
          apps: r.ok ? { state: "ready", items: applicationsOf(r.value) } : { state: "error", error: r.error },
        })),
      );
    },
    [nodes, bridge],
  );

  const pick = useCallback(
    async (target: FoundryTarget) => {
      const text = foundryText(target);
      try {
        await bridge.sendMessage(foundryContent(target));
        setStatus({ text: `Inserted ${text}`, error: false });
      } catch (err) {
        setStatus({ text: err instanceof Error ? err.message : "The host did not accept the insert.", error: true });
      }
    },
    [bridge],
  );

  const open = useCallback(
    async (app: Application) => {
      const url = app.url;
      if (!url) return;
      if (!bridge.canOpenLinks()) {
        // The host cannot open links from an app: hand the link to the chat,
        // where the host renders it, and show the URL so it can be copied.
        try {
          await bridge.sendMessage(appLinkContent({ ...app, url }));
          setStatus({ text: `This host cannot open links from apps; a link to ${app.name} was inserted into the chat: ${url}`, error: false });
        } catch (err) {
          setStatus({ text: `${err instanceof Error ? err.message : "The host did not accept the insert."} ${app.name} is at ${url}`, error: true });
        }
        return;
      }
      try {
        await bridge.openLink(url);
        setStatus({ text: `Opened ${app.name} in a new window`, error: false });
      } catch (err) {
        setStatus({ text: `${err instanceof Error ? err.message : "The host did not open the link."} ${app.name} is at ${url}`, error: true });
      }
    },
    [bridge],
  );

  const refresh = useCallback(async () => {
    setRefreshError(null);
    const r = await bridge.callTool<unknown>(FOUNDRY_TOOLS.picker, {});
    if (r.ok) {
      inflight.current.clear();
      setNodes(workspaceNodes(workspacesOf(r.value)));
    } else {
      setRefreshError(r.error);
    }
  }, [bridge]);

  return (
    <div class="explorer picker">
      <header class="bar">
        <span class="wordmark">Foundry · Workspaces</span>
        <span class="muted small" style="flex:1">Click a name to insert it into the chat; click an application to open it</span>
        <button type="button" class="ghost" onClick={refresh} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {refreshError && <p class="error" role="alert">{refreshError}</p>}
      {status && <p class={`status ${status.error ? "error" : "muted"}`} role="status">{status.text}</p>}
      <nav class="tree picker-tree" aria-label="Foundry">
        {workspaces === null ? (
          <p class="muted">Loading workspaces…</p>
        ) : (
          <ul role="tree">
            {nodes.map((w) => {
              const ref = w.workspace.ref;
              const target: FoundryTarget = { kind: "workspace", workspace: ref };
              return (
                <li key={ref} role="treeitem" aria-expanded={w.open}>
                  <div class="row">
                    <button type="button" class="toggle" onClick={() => toggleWorkspace(ref)} aria-label={w.open ? `Collapse ${ref}` : `Expand ${ref}`}>
                      <Icon name="chevron" title={w.open ? "Collapse" : "Expand"} class={w.open ? "open" : ""} />
                    </button>
                    <button type="button" class="pick" onClick={() => pick(target)} title={`Insert ${foundryText(target)}`}>
                      <Icon name="workspace" title="Workspace" />
                      <span class="name">{ref}</span>
                      {w.workspace.name !== ref && <span class="muted small">{w.workspace.name}</span>}
                    </button>
                  </div>
                  {w.open && (
                    <ul role="group">
                      {w.projects.state === "loading" && <li class="muted indent">Loading…</li>}
                      {w.projects.state === "error" && <li class="error indent">{w.projects.error}</li>}
                      {w.projects.state === "ready" && w.projects.items.length === 0 && <li class="muted indent">No projects</li>}
                      {w.projects.state === "ready" && w.projects.items.map((p) => {
                        const pt: FoundryTarget = { kind: "project", workspace: ref, project: p.project.ref };
                        return (
                          <li key={p.project.ref} role="treeitem" aria-expanded={p.open}>
                            <div class="row indent">
                              <button type="button" class="toggle" onClick={() => toggleProject(ref, p.project.ref)} aria-label={p.open ? `Collapse ${p.project.ref}` : `Expand ${p.project.ref}`}>
                                <Icon name="chevron" title={p.open ? "Collapse" : "Expand"} class={p.open ? "open" : ""} />
                              </button>
                              <button type="button" class="pick" onClick={() => pick(pt)} title={`Insert ${foundryText(pt)}`}>
                                <Icon name="project" title="Project" />
                                <span class="name">{p.project.ref}</span>
                                {p.project.private && <span class="badge">private</span>}
                              </button>
                            </div>
                            {p.open && (
                              <ul role="group">
                                {p.apps.state === "loading" && <li class="muted indent2">Loading…</li>}
                                {p.apps.state === "error" && <li class="error indent2">{p.apps.error}</li>}
                                {p.apps.state === "ready" && p.apps.items.length === 0 && <li class="muted indent2">No applications</li>}
                                {p.apps.state === "ready" && p.apps.items.map((a) => {
                                  const at: FoundryTarget = { kind: "application", workspace: ref, project: p.project.ref, id: a.id, name: a.name };
                                  return (
                                    <li key={a.id} role="treeitem">
                                      <div class="row">
                                        <button
                                          type="button"
                                          class="pick leaf indent"
                                          onClick={() => (a.url ? open(a) : pick(at))}
                                          title={a.url ? (bridge.canOpenLinks() ? `Open ${a.name} in a new window (${a.url})` : `Insert a link to ${a.name} (${a.url}) into the chat`) : `Insert ${foundryText(at)}`}
                                        >
                                          <Icon name="application" title="Application" />
                                          <span class="name">{a.name}</span>
                                          <span class="badge" title="Status">{a.status}</span>
                                        </button>
                                        {a.url && (
                                          <button type="button" class="ghost small" onClick={() => pick(at)} title={`Insert ${foundryText(at)}`} aria-label={`Insert ${a.name}`}>
                                            insert
                                          </button>
                                        )}
                                      </div>
                                    </li>
                                  );
                                })}
                              </ul>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </nav>
    </div>
  );
}
