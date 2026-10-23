package foundrytools

import (
	"regexp"
	"strings"
)

// agentPodName is compute's own naming of Project-less agent pods,
// agent--<workspace>--<principal>--<hash> (core/compute/agent_pods.py).
// The workspace tag never contains "--" (agent_pods._tag collapses runs of
// non-alphanumerics into one "-"), so the lazy group stops at the right
// separator. The tag is lossy ("a.b" and "a-b" both become "a-b").
var agentPodName = regexp.MustCompile(`^agent--([a-z0-9._-]+?)--`)

// attributeWorkspace names the Foundry workspace a Runtime belongs to, or ""
// when it cannot be attributed. In priority order (live-data rule, F1):
//  1. the row's own workspace_ref (the detail route sets it for agent pods;
//     the list serializer may start emitting it);
//  2. the organization part of project_ref ("<org>/<repo>", authoritative);
//  3. for agent Runtimes, the workspace tag of compute's generated name;
//  4. otherwise nothing: the Runtime is excluded from every workspace.
//
// The result is lower case (Forgejo organization names are
// case-insensitive; workspace_ref arguments are lower case).
func attributeWorkspace(workspaceRef, projectRef, runtimeType, name string) string {
	if ws := strings.TrimSpace(workspaceRef); ws != "" {
		return strings.ToLower(ws)
	}
	if pr := strings.TrimSpace(projectRef); pr != "" {
		org, _, _ := strings.Cut(pr, "/")
		return strings.ToLower(org)
	}
	if runtimeType == "agent" {
		if m := agentPodName.FindStringSubmatch(name); m != nil {
			return m[1]
		}
	}
	return ""
}
