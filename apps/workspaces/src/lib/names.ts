import type { PromptOptions } from "@catalyst/ui";

/**
 * Workspace and project naming rules, mirrored from the compute service
 * (services/compute/foundry_files.py: WorkspaceCreate, ProjectCreate) so the
 * prompts can explain a bad name before it is sent. The server still decides.
 */
const WORKSPACE_NAME = /^[a-z][a-z0-9-]{1,39}$/;
const PROJECT_NAME = /^[A-Za-z0-9._-]{1,100}$/;

export const WORKSPACE_NAME_HINT =
  "2 to 40 characters: lowercase letters, numbers and hyphens, starting with a letter.";
export const PROJECT_NAME_HINT =
  "Up to 100 characters: letters, numbers, dots, hyphens and underscores.";

export function workspaceNameError(name: string): string | null {
  if (!name) return "Enter a workspace name.";
  if (!/^[a-z]/.test(name)) return "Start with a lowercase letter.";
  if (/[^a-z0-9-]/.test(name)) return "Use only lowercase letters, numbers and hyphens.";
  return WORKSPACE_NAME.test(name) ? null : "Use 2 to 40 characters.";
}

export function projectNameError(name: string): string | null {
  if (!name) return "Enter a project name.";
  if (name === "." || name === "..") return "Choose a name other than dots.";
  if (/[^A-Za-z0-9._-]/.test(name)) return "Use only letters, numbers, dots, hyphens and underscores.";
  return PROJECT_NAME.test(name) ? null : "Use at most 100 characters.";
}

export const NEW_WORKSPACE_PROMPT: PromptOptions = {
  title: "New workspace",
  label: "Workspace name",
  hint: WORKSPACE_NAME_HINT,
  confirmLabel: "Create workspace",
  validate: workspaceNameError,
};

export const newProjectPrompt = (workspace: string): PromptOptions => ({
  title: `New project in "${workspace}"`,
  label: "Project name",
  hint: PROJECT_NAME_HINT,
  confirmLabel: "Create project",
  validate: projectNameError,
});
