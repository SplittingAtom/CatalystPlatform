/**
 * Framework presets for Run-from-repo Application Workloads.
 *
 * A preset synthesizes the `app_command` the compute service injects into the
 * pod (`sh -c <command>`). Every synthesized command routes through
 * `foundry-app-run`, the dependency bootstrap baked into the python-app /
 * node-app runtime images (venv + requirements.txt / npm install, then exec).
 *
 * Only the final command/port/health-path are persisted server-side — the
 * preset and entry file are dialog-local inputs.
 */

export type AppPresetId = "streamlit" | "flask" | "django" | "python" | "node" | "custom";

export type AppContainerSlug = "python-app" | "node-app";

export interface AppPreset {
  id: AppPresetId;
  label: string;
  blurb: string;
  /** Builtin Container the preset runs on (seeded by run_from_repo_apps.sql). */
  containerSlug: AppContainerSlug;
  defaultPort: number;
  /** Liveness HTTP path, when the framework ships one. */
  healthPath: string | null;
  /** Entry-file picker filter; empty = no picker (custom command). */
  entryExtensions: string[];
  /** Pins the entry file (Django's manage.py); hides the free file choice. */
  fixedEntry?: string;
  /** Packages foundry-app-run must guarantee beyond requirements.txt. */
  ensure: string[];
  /** Inner command, wrapped by buildAppCommand. */
  synth: (entry: string, port: number) => string;
}

export const APP_PRESETS: AppPreset[] = [
  {
    id: "streamlit", label: "Streamlit", blurb: "Data app from a Streamlit script",
    containerSlug: "python-app", defaultPort: 8501, healthPath: "/_stcore/health",
    entryExtensions: [".py"], ensure: ["streamlit"],
    synth: (e, p) =>
      `streamlit run ${e} --server.port ${p} --server.address 0.0.0.0 --server.headless true`,
  },
  {
    id: "flask", label: "Flask", blurb: "Flask web app (development server)",
    containerSlug: "python-app", defaultPort: 5000, healthPath: null,
    entryExtensions: [".py"], ensure: ["flask"],
    synth: (e, p) => `flask --app ${e} run --host 0.0.0.0 --port ${p}`,
  },
  {
    id: "django", label: "Django", blurb: "Django project (manage.py runserver)",
    containerSlug: "python-app", defaultPort: 8000, healthPath: null,
    entryExtensions: [".py"], fixedEntry: "manage.py", ensure: ["django"],
    synth: (e, p) => `python ${e} runserver 0.0.0.0:${p}`,
  },
  {
    id: "python", label: "Plain Python", blurb: "Any Python script that serves a port",
    containerSlug: "python-app", defaultPort: 8000, healthPath: null,
    entryExtensions: [".py"], ensure: [],
    synth: (e) => `python ${e}`,
  },
  {
    id: "node", label: "Node.js", blurb: "Node script (npm install first when package.json exists)",
    containerSlug: "node-app", defaultPort: 3000, healthPath: null,
    entryExtensions: [".js", ".mjs", ".cjs", ".ts"], ensure: [],
    synth: (e) => `node ${e}`,
  },
  {
    id: "custom", label: "Custom command", blurb: "Anything the runtime image can run",
    containerSlug: "python-app", defaultPort: 8000, healthPath: null,
    entryExtensions: [], ensure: [],
    synth: () => "",
  },
];

export const findPreset = (id: AppPresetId): AppPreset =>
  APP_PRESETS.find((p) => p.id === id) ?? APP_PRESETS[APP_PRESETS.length - 1];

/** Full app_command: foundry-app-run [--ensure pkg]... -- <inner command>. */
export function buildAppCommand(preset: AppPreset, entry: string, port: number): string {
  const inner = preset.synth(entry, port);
  if (!inner) return "";
  const ensure = preset.ensure.map((pkg) => `--ensure ${pkg} `).join("");
  return `foundry-app-run ${ensure}-- ${inner}`;
}

/** Default entry file for a preset given the repo's file list. */
export function suggestEntry(preset: AppPreset, files: string[]): string {
  if (preset.fixedEntry) return files.includes(preset.fixedEntry) ? preset.fixedEntry : "";
  const candidates = preset.containerSlug === "node-app"
    ? ["index.js", "server.js", "app.js", "main.js", "src/index.js"]
    : ["app.py", "main.py", "streamlit_app.py", "src/app.py", "src/main.py"];
  return candidates.find((c) => files.includes(c)) ?? "";
}
