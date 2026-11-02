package foundrytools

import "strings"

// attributeWorkspace names the Foundry workspace a Runtime belongs to, or ""
// when it cannot be attributed. In priority order (live-data rule, F1):
//  1. the row's own workspace_ref (the list serializer may start emitting it);
//  2. the organization part of project_ref ("<org>/<repo>", authoritative);
//  3. otherwise nothing: the Runtime is excluded from every workspace.
//
// Agent Runtimes (Project-less pods named by compute) are never attributed:
// they are hidden from the server altogether (hiddenRuntime).
//
// The result is lower case (Forgejo organization names are
// case-insensitive; workspace_ref arguments are lower case).
func attributeWorkspace(workspaceRef, projectRef string) string {
	if ws := strings.TrimSpace(workspaceRef); ws != "" {
		return strings.ToLower(ws)
	}
	if pr := strings.TrimSpace(projectRef); pr != "" {
		org, _, _ := strings.Cut(pr, "/")
		return strings.ToLower(org)
	}
	return ""
}
