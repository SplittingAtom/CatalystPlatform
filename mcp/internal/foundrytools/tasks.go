// The task-level tools (CAT-393; spec "Foundry for Kaiju Agents" §4.3):
// deploy_model, test_model, deploy_app, get_deployment, rollback_deployment,
// share_deployment, release_update and delete_deployment.
//
// They name a deployment by workspace, project, kind and name, never by a
// Runtime id, port or subdomain (MCP-5). Nothing here waits for a long
// operation: a deploy starts and returns, and get_deployment is what the
// agent polls (MCP-1; Kaiju ends an MCP call after 55 seconds).
//
// Private and shared actions are separate tools because Kaiju decides
// approvals by tool (MCP-2): deploy_model, deploy_app and rollback_deployment
// refuse a target that anyone but its owner can use and name release_update.
// A new model or application is created private in the request that creates
// it (decision D4), so there is no moment in which it is open.
//
// Models live in the serving control plane, applications in compute. Like
// every other tool the server decides nothing itself: the caller's credential
// travels to both, and their refusals come back in plain words (MCP-4).
package foundrytools

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	kindModel = "model"
	kindApp   = "app"
)

var (
	deploymentKinds = []string{kindModel, kindApp}
	// modelSlugPattern is the serving registry's slug rule (registry_api._SLUG_RE).
	modelSlugPattern = regexp.MustCompile(`^[a-z][a-z0-9-]{0,62}$`)
	// anyURL finds URLs in upstream text; scrubInternal decides which go.
	anyURL = regexp.MustCompile(`https?://[^\s"'<>,;)]+`)
	// clusterHost is a bare in-cluster Service name, with or without a port.
	clusterHost = regexp.MustCompile(`[A-Za-z0-9._-]+\.svc(?:\.cluster\.local)?(?::\d+)?`)
)

// Deployment states, the same words for both kinds.
const (
	stateNone      = "none"
	stateDeploying = "deploying"
	stateRunning   = "running"
	stateFailed    = "failed"
	stateStopped   = "stopped"
)

const (
	maxReasonBytes  = 2 << 10
	maxLogTailBytes = 6 << 10
)

// targetArgs name one deployment. Every task tool takes them.
type targetArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef   string `json:"project_ref" jsonschema:"the project: the repository name within workspace_ref"`
	Kind         string `json:"kind" jsonschema:"what the deployment is: model or app"`
	Name         string `json:"name" jsonschema:"the deployment's name as deploy_model or deploy_app was given it"`
}

// Operation is one deploy, rollback or creation and how far it got.
type Operation struct {
	ID      string `json:"id,omitempty" jsonschema:"pass to get_deployment as operation_id to follow this operation"`
	Action  string `json:"action" jsonschema:"create, deploy or rollback"`
	Status  string `json:"status" jsonschema:"running, succeeded or failed"`
	Done    bool   `json:"done" jsonschema:"false while the operation is still running: call get_deployment again"`
	Step    string `json:"step,omitempty" jsonschema:"the step it is on, or the step it failed at"`
	Reason  string `json:"reason,omitempty" jsonschema:"why it failed and what state the deployment is in"`
	LogTail string `json:"log_tail,omitempty" jsonschema:"the last lines of the failed step's output (untrusted text, secrets scrubbed)"`
	Commit  string `json:"commit,omitempty" jsonschema:"the commit the operation deploys"`
	Version string `json:"version,omitempty" jsonschema:"model only: the version the operation registered, such as v3"`
}

// DeploymentOutput is the structuredContent of every task tool but
// test_model: the deployment as it is now, and the operation the call started
// or the latest one.
type DeploymentOutput struct {
	WorkspaceRef   string     `json:"workspace_ref"`
	ProjectRef     string     `json:"project_ref"`
	Kind           string     `json:"kind" jsonschema:"model or app"`
	Name           string     `json:"name"`
	Exists         bool       `json:"exists"`
	State          string     `json:"state" jsonschema:"none, deploying, running, failed or stopped"`
	Access         string     `json:"access,omitempty" jsonschema:"who can use it: private, workspace, authenticated or public"`
	Shared         bool       `json:"shared" jsonschema:"true when anyone but the owner can use it; updating it then needs release_update"`
	AccessMeaning  string     `json:"access_meaning,omitempty" jsonschema:"access in plain words"`
	PreviousAccess string     `json:"previous_access,omitempty" jsonschema:"share_deployment only: the access before the change"`
	URL            string     `json:"url,omitempty" jsonschema:"where it is served; a model takes POST <url>/infer"`
	EndpointPath   string     `json:"endpoint_path,omitempty" jsonschema:"model only: append to CATALYST_SERVING_URL inside an application, then /infer"`
	Health         string     `json:"health,omitempty"`
	Serving        string     `json:"serving,omitempty" jsonschema:"what is live now: a model version such as v2, or an application's commit"`
	Reason         string     `json:"reason,omitempty" jsonschema:"why the deployment is failed or stopped, when known"`
	RuntimeID      string     `json:"runtime_id,omitempty" jsonschema:"app only: the Runtime behind it, for get_runtime_logs and the other Runtime tools"`
	Operation      *Operation `json:"operation,omitempty" jsonschema:"the operation this call started, or the one asked for, or the latest"`
	Deleted        bool       `json:"deleted,omitempty" jsonschema:"delete_deployment only"`
	Next           string     `json:"next" jsonschema:"what to call next"`
}

// target is a validated targetArgs.
type target struct {
	workspace, project, kind, name string
}

func (t target) label() string {
	noun := "Model"
	if t.kind == kindApp {
		noun = "Application"
	}
	return fmt.Sprintf("%s %s in %s/%s", noun, t.name, t.workspace, t.project)
}

func (t target) output() DeploymentOutput {
	return DeploymentOutput{WorkspaceRef: t.workspace, ProjectRef: t.project, Kind: t.kind, Name: t.name, State: stateNone}
}

// checkTarget validates the four naming arguments; kind may be forced by a
// tool that serves one kind only.
func checkTarget(in targetArgs) (target, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return target{}, err
	}
	if err := checkRepoRef(in.ProjectRef); err != nil {
		return target{}, err
	}
	switch in.Kind {
	case kindModel:
		if !modelSlugPattern.MatchString(in.Name) {
			return target{}, invalidParams("name must be a model name: lower case letters, digits and '-', starting with a letter, at most 63 characters")
		}
	case kindApp:
		if !labelPattern.MatchString(in.Name) {
			return target{}, invalidParams("name must be an application name: lower case letters, digits and '-', starting with a letter or digit, at most 31 characters")
		}
	default:
		return target{}, invalidParams("kind must be model or app")
	}
	return target{workspace: in.WorkspaceRef, project: in.ProjectRef, kind: in.Kind, name: in.Name}, nil
}

// upstream is one of the two services a task tool calls.
type upstream struct {
	client *proxy.Client
	name   string // in messages: "Foundry" never names a host
}

func computeOf(d Deps) upstream { return upstream{client: d.Proxy, name: "compute"} }
func servingOf(d Deps) upstream { return upstream{client: d.Serving, name: "serving"} }

// send performs one request with the caller's credential and returns the
// upstream's status and body, whatever the status. Transport failures are
// the proxy's JSON-RPC errors.
func (u upstream) send(ctx context.Context, req *mcp.CallToolRequest, method, path, route string, body any) (proxy.Response, error) {
	if u.client == nil {
		return proxy.Response{}, toolFailure{text: "This server is not connected to Foundry Model Serving, so model deployments cannot be managed here. " +
			"Nothing was changed. Ask a platform administrator to set MCP_FOUNDRY_SERVING_BASE_URL."}
	}
	return u.client.CallRaw(ctx, req, proxy.Request{Method: method, Path: path, Route: route, JSON: body})
}

// refused turns an upstream answer of 400 or more into a failure that says
// what was refused, why (the upstream's own words, cleaned) and what to do.
func refused(what string, resp proxy.Response, next string) error {
	detail := plainDetail(resp.Body)
	if detail == "" {
		detail = statusMeaning(resp.Status)
	}
	msg := fmt.Sprintf("%s was refused (status %d): %s", what, resp.Status, strings.TrimRight(detail, ". "))
	if next == "" {
		next = statusAdvice(resp.Status)
	}
	return toolFailure{text: msg + ". " + next}
}

// plainDetail is the upstream's error detail as one cleaned paragraph: a
// string detail, or FastAPI's validation list joined, never raw JSON. In-cluster
// addresses are removed and secrets scrubbed.
func plainDetail(body []byte) string {
	var e struct {
		Detail json.RawMessage `json:"detail"`
	}
	if json.Unmarshal(body, &e) != nil || len(e.Detail) == 0 {
		return ""
	}
	var s string
	if json.Unmarshal(e.Detail, &s) == nil {
		return cleanReason(s)
	}
	var items []struct {
		Loc []any  `json:"loc"`
		Msg string `json:"msg"`
	}
	if json.Unmarshal(e.Detail, &items) == nil && len(items) > 0 {
		parts := make([]string, 0, len(items))
		for _, it := range items {
			field := ""
			if n := len(it.Loc); n > 0 {
				field = fmt.Sprint(it.Loc[n-1]) + ": "
			}
			parts = append(parts, field+it.Msg)
		}
		return cleanReason(strings.Join(parts, "; "))
	}
	return ""
}

const addressRemoved = "[address removed]"

// scrubInternal removes addresses that only mean something inside the
// cluster: a URL whose host is a single label (http://compute:8000), an IP
// address, or a .svc / .local / .internal name, and bare Service names.
// Public URLs stay: pip's and git's messages need theirs.
func scrubInternal(s string) string {
	s = anyURL.ReplaceAllStringFunc(s, func(raw string) string {
		u, err := url.Parse(raw)
		if err != nil {
			return addressRemoved
		}
		host := strings.ToLower(u.Hostname())
		if !strings.Contains(host, ".") || net.ParseIP(host) != nil {
			return addressRemoved
		}
		for _, suffix := range []string{".svc", ".local", ".internal"} {
			if strings.HasSuffix(host, suffix) {
				return addressRemoved
			}
		}
		return raw
	})
	return clusterHost.ReplaceAllString(s, addressRemoved)
}

// cleanReason makes untrusted upstream text safe to show in a sentence.
func cleanReason(s string) string {
	return cleanHead(strings.TrimSpace(scrubInternal(cleanLine(s, maxReasonBytes))), maxReasonBytes)
}

// cleanTail is cleanReason for multi-line log output: the end is kept.
func cleanTail(s string) string {
	out, _ := cleanBlock(scrubInternal(s), maxLogTailBytes)
	return strings.TrimSpace(out)
}

func statusMeaning(status int) string {
	switch {
	case status == http.StatusUnauthorized:
		return "your credential was not accepted"
	case status == http.StatusForbidden:
		return "you are not allowed to do this"
	case status == http.StatusNotFound:
		return "it was not found"
	case status == http.StatusConflict:
		return "it conflicts with the deployment's present state"
	case status == http.StatusTooManyRequests:
		return "a limit was reached"
	case status >= 500:
		return "Foundry could not complete the request"
	}
	return "the request was not accepted"
}

func statusAdvice(status int) string {
	switch {
	case status == http.StatusUnauthorized:
		return "Reconnect to the Foundry MCP server and try again."
	case status == http.StatusForbidden:
		return "Ask the owner, or a workspace admin, to do this or to give you access. Nothing was changed."
	case status == http.StatusTooManyRequests:
		return "Wait a minute, or free a deployment first, then try again."
	case status >= 500:
		return "Nothing you sent was wrong. Try again in a minute; if it keeps failing, tell the person you are working for."
	}
	return "Correct the request and call the tool again."
}

// decodeAnswer decodes a success body that must be a JSON object.
func decodeAnswer(resp proxy.Response, what string) (map[string]any, error) {
	if len(bytes.TrimSpace(resp.Body)) == 0 {
		return map[string]any{}, nil
	}
	var obj map[string]any
	if err := json.Unmarshal(resp.Body, &obj); err != nil || obj == nil {
		return nil, toolFailure{text: what + " returned an answer this server could not read. Call get_deployment to see the deployment's state."}
	}
	return obj, nil
}

func registerGetDeployment(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_deployment", description: descGetDeployment, annotations: readOnly(),
		enums: map[string][]string{"kind": deploymentKinds}},
		func(ctx context.Context, req *mcp.CallToolRequest, in getDeploymentArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(in.targetArgs)
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			if in.OperationID != "" && !validUUID(in.OperationID) {
				return nil, DeploymentOutput{}, invalidParams("operation_id is not an operation id (the id a deploy tool returned)")
			}
			var out DeploymentOutput
			if t.kind == kindModel {
				out, err = modelStatus(ctx, req, d, t, in.OperationID)
			} else {
				out, err = appStatus(ctx, req, d, t, in.OperationID)
			}
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			out.Next = nextAfterStatus(out)
			return textResult(statusSummary(t, out), out), out, nil
		})
}

type getDeploymentArgs struct {
	targetArgs
	OperationID string `json:"operation_id,omitempty" jsonschema:"optional: the operation id a deploy tool returned; default the latest operation"`
}

type deployModelArgs struct {
	WorkspaceRef    string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef      string `json:"project_ref" jsonschema:"the project: the repository name within workspace_ref"`
	Name            string `json:"name" jsonschema:"the model's name: lower case letters, digits and '-', starting with a letter, at most 63"`
	Path            string `json:"path,omitempty" jsonschema:"the model file inside the project; default models/<name>/model.tar.gz"`
	Ref             string `json:"ref,omitempty" jsonschema:"branch, tag or commit sha holding the file; default the project's default branch"`
	ResourceProfile string `json:"resource_profile,omitempty" jsonschema:"size of a first deployment; default small"`
	Signature       string `json:"signature,omitempty" jsonschema:"only for a bare XGBoost booster file: its MLflow signature as JSON"`
}

type deployAppArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef   string `json:"project_ref" jsonschema:"the project: the repository name within workspace_ref"`
	Name         string `json:"name" jsonschema:"the application's name: lower case letters, digits and '-', at most 31"`
	Ref          string `json:"ref,omitempty" jsonschema:"branch, tag or commit sha to deploy to an existing application; default main"`
	Container    string `json:"container,omitempty" jsonschema:"only when creating: the Container's slug from list_containers; default python-app"`
	Subdomain    string `json:"subdomain,omitempty" jsonschema:"only when creating: the URL's first label; default <workspace>-<project>-<name>"`
}

type rollbackDeploymentArgs struct {
	targetArgs
	Version *int64 `json:"version,omitempty" jsonschema:"model only: the version number to return to; default the version served before"`
	SHA     string `json:"sha,omitempty" jsonschema:"app only: a commit among the last 5 deploys; default the previous deploy"`
}

type shareDeploymentArgs struct {
	targetArgs
	Access string `json:"access" jsonschema:"who may use it: private or workspace (both kinds), authenticated or public (apps only)"`
}

type releaseUpdateArgs struct {
	targetArgs
	Action  string `json:"action,omitempty" jsonschema:"deploy (default) or rollback"`
	Ref     string `json:"ref,omitempty" jsonschema:"deploy: branch, tag or commit sha; default main for an app, the default branch for a model"`
	Path    string `json:"path,omitempty" jsonschema:"model deploy only: the model file inside the project; default models/<name>/model.tar.gz"`
	Version *int64 `json:"version,omitempty" jsonschema:"model rollback only: the version number to return to"`
	SHA     string `json:"sha,omitempty" jsonschema:"app rollback only: a commit among the last 5 deploys"`
}

type deleteDeploymentArgs struct {
	targetArgs
	Confirm bool `json:"confirm,omitempty" jsonschema:"must be true: the deployment is removed for good"`
}

var (
	resourceProfiles  = []string{"small", "medium", "large"}
	releaseActions    = []string{"deploy", "rollback"}
	modelAccessLevels = []string{"private", "workspace"}
	appAccessLevels   = []string{"private", "workspace", "authenticated", "public"}
)

// registerTaskTools adds the mutating task tools. get_deployment is a read
// tool and is registered separately, so it stays with mutations disabled.
func registerTaskTools(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "deploy_model", description: descDeployModel, annotations: mutation(false),
		enums: map[string][]string{"resource_profile": resourceProfiles}},
		func(ctx context.Context, req *mcp.CallToolRequest, in deployModelArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(targetArgs{WorkspaceRef: in.WorkspaceRef, ProjectRef: in.ProjectRef, Kind: kindModel, Name: in.Name})
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			return finish(t, "deploy_model", func() (DeploymentOutput, error) {
				return deployModel(ctx, req, d, t, modelSource{path: in.Path, ref: in.Ref, profile: in.ResourceProfile, signature: in.Signature}, false)
			})
		})
	addTyped(r, toolSpec{name: "deploy_app", description: descDeployApp, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in deployAppArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(targetArgs{WorkspaceRef: in.WorkspaceRef, ProjectRef: in.ProjectRef, Kind: kindApp, Name: in.Name})
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			return finish(t, "deploy_app", func() (DeploymentOutput, error) {
				return deployApp(ctx, req, d, t, in)
			})
		})
	addTyped(r, toolSpec{name: "rollback_deployment", description: descRollbackDeployment, annotations: mutation(false),
		enums: map[string][]string{"kind": deploymentKinds}},
		func(ctx context.Context, req *mcp.CallToolRequest, in rollbackDeploymentArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(in.targetArgs)
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			if err := checkRollbackTarget(t, in.Version, in.SHA); err != nil {
				return nil, DeploymentOutput{}, err
			}
			return finish(t, "rollback_deployment", func() (DeploymentOutput, error) {
				if t.kind == kindModel {
					return rollbackModel(ctx, req, d, t, in.Version, false)
				}
				return updateApp(ctx, req, d, t, "rollback", in.SHA, false)
			})
		})
	addTyped(r, toolSpec{name: "release_update", description: descReleaseUpdate, annotations: mutation(true),
		enums: map[string][]string{"kind": deploymentKinds, "action": releaseActions}},
		func(ctx context.Context, req *mcp.CallToolRequest, in releaseUpdateArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(in.targetArgs)
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			action := in.Action
			if action == "" {
				action = "deploy"
			}
			if action != "deploy" && action != "rollback" {
				return nil, DeploymentOutput{}, invalidParams("action must be deploy or rollback")
			}
			if action == "rollback" {
				if err := checkRollbackTarget(t, in.Version, in.SHA); err != nil {
					return nil, DeploymentOutput{}, err
				}
			}
			return finish(t, "release_update", func() (DeploymentOutput, error) {
				switch {
				case t.kind == kindModel && action == "deploy":
					return deployModel(ctx, req, d, t, modelSource{path: in.Path, ref: in.Ref}, true)
				case t.kind == kindModel:
					return rollbackModel(ctx, req, d, t, in.Version, true)
				case action == "deploy":
					return updateApp(ctx, req, d, t, "deploy", in.Ref, true)
				}
				return updateApp(ctx, req, d, t, "rollback", in.SHA, true)
			})
		})
	addTyped(r, toolSpec{name: "share_deployment", description: descShareDeployment, annotations: mutation(true),
		enums: map[string][]string{"kind": deploymentKinds, "access": appAccessLevels}},
		func(ctx context.Context, req *mcp.CallToolRequest, in shareDeploymentArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(in.targetArgs)
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			if err := checkAccess(t, in.Access); err != nil {
				return nil, DeploymentOutput{}, err
			}
			return finish(t, "share_deployment", func() (DeploymentOutput, error) {
				if t.kind == kindModel {
					return shareModel(ctx, req, d, t, in.Access)
				}
				return shareApp(ctx, req, d, t, in.Access)
			})
		})
	addTyped(r, toolSpec{name: "delete_deployment", description: descDeleteDeployment, annotations: mutation(true),
		enums: map[string][]string{"kind": deploymentKinds}},
		func(ctx context.Context, req *mcp.CallToolRequest, in deleteDeploymentArgs) (*mcp.CallToolResult, DeploymentOutput, error) {
			t, err := checkTarget(in.targetArgs)
			if err != nil {
				return nil, DeploymentOutput{}, err
			}
			return finish(t, "delete_deployment", func() (DeploymentOutput, error) {
				if t.kind == kindModel {
					return deleteModel(ctx, req, d, t, in.Confirm)
				}
				return deleteApp(ctx, req, d, t, in.Confirm)
			})
		})
	registerTestModel(r, d)
}

// finish shapes a mutating task tool's result: the summary names the target
// and ends with what to call next.
func finish(t target, tool string, run func() (DeploymentOutput, error)) (*mcp.CallToolResult, DeploymentOutput, error) {
	out, err := run()
	if err != nil {
		return nil, DeploymentOutput{}, err
	}
	return textResult(changeSummary(t, tool, out), out), out, nil
}

// guarded runs change under the caller's mutation limits. It is taken only
// once a tool is about to change something, so a refused call spends none.
func guarded[T any](ctx context.Context, req *mcp.CallToolRequest, d Deps, change func() (T, error)) (T, error) {
	release, err := admitMutation(ctx, req, d)
	if err != nil {
		var zero T
		return zero, err
	}
	defer release()
	return change()
}

func checkRollbackTarget(t target, version *int64, sha string) error {
	if t.kind == kindModel {
		if sha != "" {
			return invalidParams("sha applies to an app; for a model pass version (a number) or nothing")
		}
		if version != nil && (*version < 1 || *version > 1_000_000) {
			return invalidParams("version must be a model version number, 1 or more")
		}
		return nil
	}
	if version != nil {
		return invalidParams("version applies to a model; for an app pass sha or nothing")
	}
	if sha != "" && !shaPattern.MatchString(sha) {
		return invalidParams("sha must be 4-64 hexadecimal characters (a commit among the last 5 deploys)")
	}
	return nil
}

func checkAccess(t target, access string) error {
	allowed := appAccessLevels
	if t.kind == kindModel {
		allowed = modelAccessLevels
	}
	for _, a := range allowed {
		if a == access {
			return nil
		}
	}
	if t.kind == kindModel {
		return invalidParams("access for a model must be private or workspace (a public model endpoint is set up in the Foundry portal by a workspace admin)")
	}
	return invalidParams("access for an app must be private, workspace, authenticated or public")
}

// sharedRefusal is the answer of a private tool given a shared target (MCP-2).
func sharedRefusal(t target, tool, access string) error {
	return toolFailure{text: fmt.Sprintf(
		"%s is shared (access %s: %s), so %s did not change it. Nothing was sent. "+
			"Updating something other people use needs the person's approval: call release_update with the same workspace_ref, project_ref, kind and name.",
		t.label(), access, accessMeaning(t, access), tool)}
}

// privateRefusal is release_update's answer for a target only its owner uses.
func privateRefusal(t target, tool string) error {
	return toolFailure{text: fmt.Sprintf(
		"%s is private, so release_update is not needed and did not change it. Nothing was sent. Call %s instead.", t.label(), tool)}
}

func missingRefusal(t target, tool string) error {
	create := "deploy_app"
	if t.kind == kindModel {
		create = "deploy_model"
	}
	return toolFailure{text: fmt.Sprintf("%s is not deployed, so %s has nothing to act on. Nothing was changed. "+
		"Check the name with get_deployment, or deploy it first with %s.", t.label(), tool, create)}
}

// accessMeaning says who can use a deployment with this access.
func accessMeaning(t target, access string) string {
	if t.kind == kindApp {
		return accessText(access, t.workspace)
	}
	switch access {
	case "private":
		return "only its owner: through test_model, and from applications and notebooks the owner owns"
	case "public":
		return "anyone on the internet, without a key"
	default:
		return fmt.Sprintf("any application or notebook in workspace %s, and anyone holding one of its keys", t.workspace)
	}
}

// isCancelled reports a call that ended because the client went away.
func isCancelled(ctx context.Context, err error) bool {
	return err != nil && (ctx.Err() != nil || errors.Is(err, context.Canceled))
}
