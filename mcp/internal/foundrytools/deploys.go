// deploy_runtime, list_deploys and rollback_runtime: Application Runtime
// deploys (Phase 4). Compute checks out the ref, records the SHA and rolls
// the pod; it decides who may (owner or super-admin) and passes refusals
// through.
//
// Compute's deploy and rollback routes answer at once with a deploy id
// (CAT-390). These two tools return the commit, so they send "wait": true and
// compute holds the call until the commit is checked out and the restart
// requested, or the deploy has failed.
package foundrytools

import (
	"context"
	"fmt"
	"net/http"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const (
	maxDeployRefRunes  = 200
	maxDeployNoteRunes = 200
	maxDeployHistory   = 5
)

var shaPattern = regexp.MustCompile(`^[0-9a-fA-F]{4,64}$`)

type deployRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the application Runtime id (a UUID from list_runtimes)"`
	Ref          string `json:"ref" jsonschema:"the branch, tag or commit sha to deploy, 1-200 characters, no whitespace, not starting with '-'"`
}

type listDeploysArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the application Runtime id (a UUID from list_runtimes)"`
}

type rollbackRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the application Runtime id (a UUID from list_runtimes)"`
	SHA          string `json:"sha,omitempty" jsonschema:"a commit sha from list_deploys (4-64 hex characters); default the previous deploy"`
}

// Deploy is one entry of a Runtime's deploy history.
type Deploy struct {
	SHA  string `json:"sha"`
	Ref  string `json:"ref"`
	At   string `json:"at"`
	Note string `json:"note,omitempty"`
}

// DeployOutput is deploy_runtime's and rollback_runtime's structuredContent.
type DeployOutput struct {
	WorkspaceRef string   `json:"workspace_ref"`
	RuntimeID    string   `json:"runtime_id"`
	Ref          string   `json:"ref"`
	CommitSHA    string   `json:"commit_sha"`
	History      []Deploy `json:"history" jsonschema:"the last deploys, newest first"`
}

// ListDeploysOutput is list_deploys' structuredContent.
type ListDeploysOutput struct {
	WorkspaceRef string   `json:"workspace_ref"`
	RuntimeID    string   `json:"runtime_id"`
	Deploys      []Deploy `json:"deploys" jsonschema:"newest first, at most 5"`
	Count        int      `json:"count"`
}

func registerListDeploys(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_deploys", description: descListDeploys, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in listDeploysArgs) (*mcp.CallToolResult, ListDeploysOutput, error) {
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, ListDeploysOutput{}, err
			}
			p, err := runtimePath(rt.ID, "deploys")
			if err != nil {
				return nil, ListDeploysOutput{}, err
			}
			const route = "/runtimes/{id}/deploys"
			body, err := getJSON(ctx, req, d, p, route)
			if err != nil {
				return nil, ListDeploysOutput{}, err
			}
			obj, err := decodeObject(body, route)
			if err != nil {
				return nil, ListDeploysOutput{}, err
			}
			deploys := projectDeploys(obj["deploys"])
			out := ListDeploysOutput{WorkspaceRef: in.WorkspaceRef, RuntimeID: rt.ID, Deploys: deploys, Count: len(deploys)}
			return textResult(fmt.Sprintf("%d deploy(s) recorded for Runtime %s (newest first).", out.Count, rt.ID), out), out, nil
		})
}

func registerDeploys(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "deploy_runtime", description: descDeployRuntime, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in deployRuntimeArgs) (*mcp.CallToolResult, DeployOutput, error) {
			if err := checkDeployRef(in.Ref); err != nil {
				return nil, DeployOutput{}, err
			}
			return runDeploy(ctx, req, d, in.WorkspaceRef, in.RuntimeID, "deploy", map[string]any{"ref": in.Ref, "wait": true})
		})
	addTyped(r, toolSpec{name: "rollback_runtime", description: descRollbackRuntime, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in rollbackRuntimeArgs) (*mcp.CallToolResult, DeployOutput, error) {
			body := map[string]any{"wait": true}
			if in.SHA != "" {
				if !shaPattern.MatchString(in.SHA) {
					return nil, DeployOutput{}, invalidParams("sha must be 4-64 hexadecimal characters (a commit sha from list_deploys)")
				}
				body["sha"] = in.SHA
			}
			return runDeploy(ctx, req, d, in.WorkspaceRef, in.RuntimeID, "rollback", body)
		})
}

// checkDeployRef bounds ref before anything is sent; compute resolves it.
func checkDeployRef(ref string) error {
	if ref == "" || utf8.RuneCountInString(ref) > maxDeployRefRunes {
		return invalidParams("ref must be 1-200 characters (a branch, tag or commit sha)")
	}
	if strings.HasPrefix(ref, "-") {
		return invalidParams("ref must not start with '-'")
	}
	for _, c := range ref {
		if unicode.IsSpace(c) || unicode.IsControl(c) {
			return invalidParams("ref must not contain whitespace or control characters")
		}
	}
	return nil
}

// runDeploy is POST /runtimes/{id}/{action} (deploy or rollback) for a
// Runtime fetchRuntime can see in the workspace.
func runDeploy(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef, runtimeID, action string, body any) (*mcp.CallToolResult, DeployOutput, error) {
	rt, err := fetchRuntime(ctx, req, d, workspaceRef, runtimeID)
	if err != nil {
		return nil, DeployOutput{}, err
	}
	p, err := runtimePath(rt.ID, action)
	if err != nil {
		return nil, DeployOutput{}, err
	}
	route := "/runtimes/{id}/" + action
	obj, err := callRuntime(ctx, req, d, http.MethodPost, p, route, body)
	if err != nil {
		return nil, DeployOutput{}, err
	}
	sha := text(obj, "commit_sha", 64)
	if id := text(obj, "deploy_id", 64); id != "" && obj["deployed"] == nil {
		// Compute stopped holding the call: the deploy is still running.
		return nil, DeployOutput{}, toolFailure{text: fmt.Sprintf(
			"the %s is still running (deploy %s, step %s); it has not failed. Check list_deploys and the Runtime's status in a minute before trying again.",
			action, id, text(obj, "step", 16))}
	}
	if deployed, _ := obj["deployed"].(bool); !deployed || sha == "" {
		return nil, DeployOutput{}, unexpected(route)
	}
	out := DeployOutput{WorkspaceRef: workspaceRef, RuntimeID: rt.ID, Ref: text(obj, "ref", maxDeployRefRunes),
		CommitSHA: sha, History: projectDeploys(obj["history"])}
	verb := "Deployed"
	if action == "rollback" {
		verb = "Rolled back to"
	}
	summary := fmt.Sprintf("%s %s (%s) %s Runtime %s; the pod is restarting.", verb, out.Ref, sha, map[string]string{"deploy": "to", "rollback": "on"}[action], rt.ID)
	return textResult(summary, out), out, nil
}

// projectDeploys allow-lists the history entries compute returns.
func projectDeploys(v any) []Deploy {
	rows, _ := v.([]any)
	out := []Deploy{}
	for _, row := range rows {
		m, ok := row.(map[string]any)
		if !ok || len(out) == maxDeployHistory {
			continue
		}
		out = append(out, Deploy{SHA: text(m, "sha", 64), Ref: text(m, "ref", maxDeployRefRunes),
			At: stamp(m, "at"), Note: text(m, "note", maxDeployNoteRunes)})
	}
	return out
}
