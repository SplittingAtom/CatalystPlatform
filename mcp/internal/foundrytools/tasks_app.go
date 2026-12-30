// The application half of the task tools: compute's Runtime routes
// (docs/workspaces/application-deploys.md). An application is the
// application Runtime named <workspace>-<project>--<name>, the name the
// portal's Project page uses, so it is found from a project and a name alone.
package foundrytools

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"sort"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	defaultAppContainer = "python-app"
	defaultAppRef       = "main"
	maxSubdomainRunes   = 63
)

// findApp reads the workspace's Runtimes with the caller's credential (the
// membership-enforced list: a non-member is refused here, by compute) and
// returns the application named for t, or nil.
func findApp(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target) (*Runtime, error) {
	p, err := workspaceRuntimesPath(t.workspace)
	if err != nil {
		return nil, err
	}
	resp, err := computeOf(d).send(ctx, req, http.MethodGet, p, routeWorkspaceRuntimes, nil)
	if err != nil {
		return nil, err
	}
	if resp.Status >= 400 {
		advice := ""
		if resp.Status == http.StatusForbidden || resp.Status == http.StatusNotFound {
			advice = fmt.Sprintf("You must be a member of workspace %s: check workspace_ref with list_workspaces, or ask a workspace admin to add you. Nothing was changed.", t.workspace)
		}
		return nil, refused("Reading the applications of workspace "+t.workspace, resp, advice)
	}
	var rows []json.RawMessage
	if json.Unmarshal(resp.Body, &rows) != nil {
		return nil, toolFailure{text: "Foundry returned a list of applications this server could not read. Try again in a minute."}
	}
	want := projectRuntimeName(t.workspace, t.project, t.name)
	var found []Runtime
	for _, raw := range rows {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		rt, ok := projectRuntime(row)
		if !ok || rt.Type != "application" || rt.WorkspaceRef != t.workspace || rt.Name != want ||
			rt.ProjectRef == "" || repoOf(rt.ProjectRef) != t.project {
			continue
		}
		found = append(found, withAppURL(rt, d.AppsBaseDomain))
	}
	switch len(found) {
	case 0:
		return nil, nil
	case 1:
		return &found[0], nil
	}
	ids := make([]string, len(found))
	for i, rt := range found {
		ids[i] = rt.ID
	}
	return nil, toolFailure{text: fmt.Sprintf("%d applications are named %s (Runtimes %s), so this tool cannot tell which one you mean. Nothing was changed. "+
		"Tell the person, and manage them by id with the Runtime tools (get_runtime, deploy_runtime, delete_runtime).", len(found), t.name, strings.Join(ids, ", "))}
}

// appAccess is the application's access tier; an application whose tier
// compute did not state is unknown, and treated as shared.
func appAccess(rt Runtime) string {
	if rt.AccessTier == "" {
		return "unknown"
	}
	return rt.AccessTier
}

func appShared(rt Runtime) bool { return appAccess(rt) != "private" }

func describeApp(t target, rt Runtime) DeploymentOutput {
	out := t.output()
	out.Exists, out.RuntimeID, out.URL = true, rt.ID, rt.URL
	out.Access, out.Shared = appAccess(rt), appShared(rt)
	out.AccessMeaning = accessMeaning(t, out.Access)
	switch rt.Status {
	case "pending", "provisioning", "starting":
		out.State = stateDeploying
	case "ready":
		out.State = stateRunning
	case "error":
		out.State = stateFailed
	case "stopped", "stopping", "paused":
		out.State = stateStopped
	default:
		out.State = rt.Status
	}
	if out.State == stateFailed || out.State == stateStopped {
		out.Reason = cleanReason(rt.StatusMessage)
	}
	return out
}

// appStatus is get_deployment for an application.
func appStatus(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, operationID string) (DeploymentOutput, error) {
	rt, err := findApp(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if rt == nil {
		if operationID != "" {
			return DeploymentOutput{}, toolFailure{text: fmt.Sprintf("%s does not exist, so it has no operation %s. Check the name, or deploy it with deploy_app.", t.label(), operationID)}
		}
		return t.output(), nil
	}
	out := describeApp(t, *rt)
	health, _, err := fetchHealth(ctx, req, d, rt.ID)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if health != nil {
		out.Health = health.Health
		if health.CrashReason != "" && out.Reason == "" && out.State != stateRunning {
			out.Reason = cleanReason(health.CrashReason)
		}
	}
	op, serving, err := appOperation(ctx, req, d, t, *rt, operationID)
	if err != nil {
		return DeploymentOutput{}, err
	}
	out.Serving = serving
	if op == nil {
		op = creationOperation(out, health)
	}
	out.Operation = op
	if !op.Done {
		out.State = stateDeploying
	}
	return out, nil
}

// appOperation is the deploy asked for, or the application's latest one,
// and the commit that is live. Only the owner may read deploys: for anyone
// else there is no operation to show, which is not an error.
func appOperation(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, rt Runtime, operationID string) (*Operation, string, error) {
	p, err := runtimePath(rt.ID, "deploys")
	if err != nil {
		return nil, "", err
	}
	resp, err := computeOf(d).send(ctx, req, http.MethodGet, p, "/runtimes/{id}/deploys", nil)
	if err != nil {
		return nil, "", err
	}
	var list struct {
		Deploys []map[string]any `json:"deploys"`
		Latest  map[string]any   `json:"latest"`
	}
	if resp.Status < 400 {
		_ = json.Unmarshal(resp.Body, &list)
	}
	serving := ""
	if len(list.Deploys) > 0 {
		serving = text(list.Deploys[0], "sha", 64)
	}
	if operationID == "" {
		if list.Latest == nil {
			return nil, serving, nil
		}
		return deployOperation(list.Latest), serving, nil
	}
	p, err = runtimePath(rt.ID, "deploys", operationID)
	if err != nil {
		return nil, "", err
	}
	resp, err = computeOf(d).send(ctx, req, http.MethodGet, p, "/runtimes/{id}/deploys/{deploy_id}", nil)
	if err != nil {
		return nil, "", err
	}
	if resp.Status >= 400 {
		return nil, "", refused("Reading operation "+operationID+" of "+t.label(), resp,
			"Call get_deployment without operation_id to see the latest operation.")
	}
	obj, err := decodeAnswer(resp, "Foundry")
	if err != nil {
		return nil, "", err
	}
	return deployOperation(obj), serving, nil
}

// deployOperation projects compute's view of one deploy attempt.
func deployOperation(view map[string]any) *Operation {
	op := &Operation{Action: "deploy", Step: token(view, "step"), Commit: text(view, "commit_sha", 64)}
	if token(view, "kind") == "rollback" {
		op.Action = "rollback"
	}
	if id, _ := view["deploy_id"].(string); validUUID(id) {
		op.ID = id
	}
	switch token(view, "status") {
	case "succeeded":
		op.Status, op.Done = "succeeded", true
	case "failed":
		op.Status, op.Done = "failed", true
		op.Reason = cleanReason(textOf(view, "reason"))
		op.LogTail = cleanTail(textOf(view, "log_tail"))
	default: // queued, running
		op.Status = "running"
	}
	return op
}

// creationOperation stands for an application's first start, which compute
// does not record as a deploy: it follows the Runtime's own status.
func creationOperation(out DeploymentOutput, health *RuntimeHealth) *Operation {
	op := &Operation{Action: "create"}
	switch out.State {
	case stateDeploying:
		op.Status, op.Step = "running", "start"
	case stateFailed:
		op.Status, op.Done, op.Step, op.Reason = "failed", true, "start", out.Reason
		if health != nil {
			op.LogTail = cleanTail(health.PreCrashLogs)
		}
		if op.Reason == "" {
			op.Reason = "The application did not start. See log_tail, or get_runtime_logs with runtime_id."
		}
	default:
		op.Status, op.Done = "succeeded", true
	}
	return op
}

// deployApp creates the application, private, or deploys a ref to it when
// it exists and is private.
func deployApp(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, in deployAppArgs) (DeploymentOutput, error) {
	if in.Ref != "" {
		if err := checkDeployRef(in.Ref); err != nil {
			return DeploymentOutput{}, err
		}
	}
	container := in.Container
	if container == "" {
		container = defaultAppContainer
	}
	if !slugPattern.MatchString(container) {
		return DeploymentOutput{}, invalidParams("container must be a Container slug from list_containers, such as python-app")
	}
	subdomain := in.Subdomain
	if subdomain == "" {
		subdomain = defaultSubdomain(t)
	}
	if !subdomainPattern.MatchString(subdomain) {
		return DeploymentOutput{}, invalidParams("subdomain must be lower case letters, digits and '-', not starting or ending with '-', at most 63 characters")
	}
	rt, err := findApp(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if rt != nil {
		return updateAppRuntime(ctx, req, d, t, *rt, "deploy", in.Ref, false)
	}
	if d.GitBaseURL == "" {
		return DeploymentOutput{}, toolFailure{text: "This server is not configured with the address of Foundry's Git service, so it cannot create an application. Nothing was changed. Ask a platform administrator to set MCP_FOUNDRY_GIT_BASE_URL."}
	}
	containerID, err := applicationContainer(ctx, req, d, t, container)
	if err != nil {
		return DeploymentOutput{}, err
	}
	// access_tier travels in the request that creates the application: it is
	// private from its first moment (decision D4).
	body := map[string]any{
		"name": projectRuntimeName(t.workspace, t.project, t.name), "type": "application",
		"runtime_id": containerID, "project_clone_url": projectCloneURL(d.GitBaseURL, t.workspace, t.project),
		"subdomain": subdomain, "access_tier": "private",
	}
	resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
		return computeOf(d).send(ctx, req, http.MethodPost, "/runtimes", "/runtimes", body)
	})
	if err != nil {
		return DeploymentOutput{}, err
	}
	if resp.Status >= 400 {
		return DeploymentOutput{}, refused("Creating "+t.label(), resp, createAppAdvice(resp.Status))
	}
	obj, err := decodeAnswer(resp, "Foundry")
	if err != nil {
		return DeploymentOutput{}, err
	}
	created, ok := projectRuntime(obj)
	if !ok {
		return DeploymentOutput{}, toolFailure{text: "Foundry accepted the application but its answer could not be read. Call get_deployment to see it."}
	}
	out := describeApp(t, withAppURL(created, d.AppsBaseDomain))
	out.State = stateDeploying
	out.Operation = &Operation{Action: "create", Status: "running", Step: "start"}
	note := "A new application runs the project's default branch; its first start installs the dependencies and can take a few minutes."
	if in.Ref != "" {
		note += " ref was not used: once state is running, call deploy_app again with ref to deploy it."
	}
	if out.Shared {
		note += " WARNING: Foundry did not create it private (access " + out.Access + "). Tell the person now; share_deployment with access=private closes it."
	}
	out.Next = followNext(t, "", note)
	return out, nil
}

// defaultSubdomain is <workspace>-<project>-<name> as a DNS label.
func defaultSubdomain(t target) string {
	s := strings.Trim(tagSeparators.ReplaceAllString(strings.ToLower(t.workspace+"-"+t.project+"-"+t.name), "-"), "-")
	if len(s) > maxSubdomainRunes {
		s = strings.Trim(s[:maxSubdomainRunes], "-")
	}
	return s
}

// applicationContainer is the id of the ready Container with this slug that
// can run an application.
func applicationContainer(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, slug string) (string, error) {
	resp, err := computeOf(d).send(ctx, req, http.MethodGet, "/containers", "/containers", nil)
	if err != nil {
		return "", err
	}
	if resp.Status >= 400 {
		return "", refused("Reading the Container catalog", resp, "")
	}
	var rows []json.RawMessage
	_ = json.Unmarshal(resp.Body, &rows)
	var usable []string
	for _, raw := range rows {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		c, ok := projectContainer(row)
		if !ok || c.Status != "ready" || !supportsApplication(c) || c.Slug == "" {
			continue
		}
		if c.Slug == slug {
			return c.ID, nil
		}
		usable = append(usable, c.Slug)
	}
	sort.Strings(usable)
	choice := "No Container that can run an application is ready; tell the person, a platform administrator must build one."
	if len(usable) > 0 {
		choice = "Call deploy_app again with container set to one of: " + strings.Join(usable, ", ") + "."
	}
	return "", toolFailure{text: fmt.Sprintf("Container %s is not ready or cannot run an application, so %s was not created. Nothing was changed. %s", slug, t.label(), choice)}
}

func supportsApplication(c Container) bool {
	for _, s := range c.SupportedTypes {
		if s == "application" {
			return true
		}
	}
	return false
}

func createAppAdvice(status int) string {
	switch status {
	case http.StatusConflict, http.StatusBadRequest, http.StatusUnprocessableEntity:
		return "If the subdomain is taken or not allowed, call deploy_app again with another subdomain. Nothing was created."
	case http.StatusTooManyRequests:
		return "You are at your limit of running applications (see get_quota). Ask the person which one to stop or delete, then deploy again."
	case http.StatusForbidden:
		return "You need permission to create Runtimes in this workspace. Ask a workspace admin; nothing was created."
	}
	return ""
}

// updateApp deploys a ref to an existing application, or rolls it back.
func updateApp(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, action, arg string, release bool) (DeploymentOutput, error) {
	if action == "deploy" && arg != "" {
		if err := checkDeployRef(arg); err != nil {
			return DeploymentOutput{}, err
		}
	}
	rt, err := findApp(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if rt == nil {
		tool := "rollback_deployment"
		if release {
			tool = "release_update"
		}
		return DeploymentOutput{}, missingRefusal(t, tool)
	}
	return updateAppRuntime(ctx, req, d, t, *rt, action, arg, release)
}

func updateAppRuntime(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, rt Runtime, action, arg string, release bool) (DeploymentOutput, error) {
	private := map[string]string{"deploy": "deploy_app", "rollback": "rollback_deployment"}[action]
	switch {
	case !release && appShared(rt):
		return DeploymentOutput{}, sharedRefusal(t, private, appAccess(rt))
	case release && !appShared(rt):
		return DeploymentOutput{}, privateRefusal(t, private)
	}
	body := map[string]any{}
	switch {
	case action == "deploy" && arg == "":
		body["ref"] = defaultAppRef
	case action == "deploy":
		body["ref"] = arg
	case arg != "":
		body["sha"] = arg
	}
	p, err := runtimePath(rt.ID, action)
	if err != nil {
		return DeploymentOutput{}, err
	}
	resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
		return computeOf(d).send(ctx, req, http.MethodPost, p, "/runtimes/{id}/"+action, body)
	})
	if err != nil {
		return DeploymentOutput{}, err
	}
	verb := map[string]string{"deploy": "Deploying to ", "rollback": "Rolling back "}[action]
	if resp.Status >= 400 {
		return DeploymentOutput{}, refused(verb+t.label(), resp, updateAppAdvice(t, rt, action, resp.Status))
	}
	obj, err := decodeAnswer(resp, "Foundry")
	if err != nil {
		return DeploymentOutput{}, err
	}
	out := describeApp(t, rt)
	out.State = stateDeploying
	out.Operation = deployOperation(obj)
	out.Operation.Action = action
	note := ""
	if rt.Status == "ready" {
		note = "If the install fails, the version running now keeps serving."
	}
	out.Next = followNext(t, out.Operation.ID, note)
	return out, nil
}

func updateAppAdvice(t target, rt Runtime, action string, status int) string {
	switch status {
	case http.StatusConflict:
		if action == "rollback" {
			return "If there is no earlier deploy, there is nothing to roll back to. If a deploy is in progress, follow it with get_deployment first. " +
				"If the application is stopped, start it with start_runtime (runtime_id " + rt.ID + ")."
		}
		return "If a deploy is already in progress, follow it with get_deployment and deploy again when it is done. " +
			"If the application is stopped, start it with start_runtime (workspace_ref " + t.workspace + ", runtime_id " + rt.ID + ") and deploy once get_deployment says running or failed."
	case http.StatusBadRequest:
		if action == "rollback" {
			return "Pass sha with a commit among the last 5 deploys (list_deploys with runtime_id " + rt.ID + "), or leave it out."
		}
		return "Check that ref is a branch, tag or commit that was pushed to the project."
	case http.StatusForbidden:
		return "Only the application's owner (or a platform admin) can deploy to it. Ask the owner; nothing was changed."
	}
	return ""
}

func shareApp(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, access string) (DeploymentOutput, error) {
	rt, err := findApp(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if rt == nil {
		return DeploymentOutput{}, missingRefusal(t, "share_deployment")
	}
	out := describeApp(t, *rt)
	previous, rolled := out.Access, false
	if previous != access {
		p, err := runtimePath(rt.ID, "access")
		if err != nil {
			return DeploymentOutput{}, err
		}
		resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
			return computeOf(d).send(ctx, req, http.MethodPatch, p, "/runtimes/{id}/access", map[string]any{"access_tier": access})
		})
		if err != nil {
			return DeploymentOutput{}, err
		}
		if resp.Status >= 400 {
			return DeploymentOutput{}, refused("Changing who can open "+t.label(), resp, shareAdvice(resp.Status))
		}
		if obj, err := decodeAnswer(resp, "Foundry"); err == nil {
			rolled, _ = obj["rolled"].(bool)
		}
	}
	out = shared(t, out, previous, access)
	if rolled {
		out.State = stateDeploying
		out.Next = "The application is restarting to apply the change: " + followNext(t, "", "") + " " + out.Next
	}
	return out, nil
}

func deleteApp(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, confirm bool) (DeploymentOutput, error) {
	rt, err := findApp(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if rt == nil {
		return DeploymentOutput{}, missingRefusal(t, "delete_deployment")
	}
	if !confirm {
		where := ""
		if rt.URL != "" {
			where = " (" + rt.URL + ")"
		}
		return DeploymentOutput{}, toolFailure{text: fmt.Sprintf(
			"Deleting %s stops it and destroys its volume and its URL%s, for good. It is used by: %s. "+
				"The project's code in the repository is not touched. Nothing was sent. To delete it, call delete_deployment again with confirm=true.",
			t.label(), where, accessMeaning(t, appAccess(*rt)))}
	}
	p, err := runtimePath(rt.ID)
	if err != nil {
		return DeploymentOutput{}, err
	}
	resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
		return computeOf(d).send(ctx, req, http.MethodDelete, p, "/runtimes/{id}", nil)
	})
	if err != nil {
		return DeploymentOutput{}, err
	}
	if resp.Status >= 400 && resp.Status != http.StatusNotFound {
		advice := ""
		if resp.Status == http.StatusForbidden {
			advice = "Only the application's owner (or a platform admin) can delete it. Ask the owner; nothing was changed."
		}
		return DeploymentOutput{}, refused("Deleting "+t.label(), resp, advice)
	}
	out := t.output()
	out.Deleted = true
	out.Next = "Nothing more to do. deploy_app with the same name creates it again from the project."
	return out, nil
}

// nextAfterStatus is get_deployment's advice for the state it reports.
func nextAfterStatus(out DeploymentOutput) string {
	t := target{workspace: out.WorkspaceRef, project: out.ProjectRef, kind: out.Kind, name: out.Name}
	deploy, update := "deploy_app", "deploy_app"
	if out.Kind == kindModel {
		deploy, update = "deploy_model", "deploy_model"
	}
	if out.Shared {
		update = "release_update"
	}
	op := out.Operation
	switch {
	case op != nil && !op.Done:
		return followNext(t, op.ID, "")
	case !out.Exists && op != nil && op.Status == "failed":
		return "Fix what operation.reason describes, push the fix to the project, and call " + deploy + " again."
	case !out.Exists:
		return "Nothing is deployed under this name. Deploy it with " + deploy + "."
	case out.Kind == kindApp && out.State == stateStopped:
		return "It is stopped, and a deploy does not start it. Start it with start_runtime (runtime_id " + out.RuntimeID + ") and follow it here; then " + update + " deploys to it, whether it runs or failed to start."
	case op != nil && op.Status == "failed":
		return "Fix what operation.reason and operation.log_tail describe, push the fix to the project, and call " + update + " again."
	case out.State == stateRunning && out.Shared:
		return "It is serving, and others can use it (see access_meaning). Its owner updates it with release_update; ask the person first."
	case out.State == stateRunning && out.Kind == kindModel:
		return "It is serving. Try it with test_model. To let others use it, ask the person, then call share_deployment."
	case out.State == stateRunning:
		return "It is serving at url. To let others open it, ask the person, then call share_deployment."
	case out.Kind == kindApp:
		return "See why with get_runtime_logs (runtime_id " + out.RuntimeID + "), fix it, and call " + update + " again."
	}
	return "Deploy a working version with " + update + "."
}

func statusSummary(t target, out DeploymentOutput) string {
	if !out.Exists && out.Operation == nil {
		return t.label() + " is not deployed. " + out.Next
	}
	s := fmt.Sprintf("%s: state %s", t.label(), out.State)
	if out.Access != "" {
		s += ", access " + out.Access
	}
	if out.Serving != "" {
		s += ", serving " + out.Serving
	}
	if out.URL != "" {
		s += ", at " + out.URL
	}
	s += "."
	if op := out.Operation; op != nil {
		s += fmt.Sprintf(" Latest operation (%s): %s", op.Action, op.Status)
		if op.Step != "" {
			s += " at step " + op.Step
		}
		s += "."
		if op.Reason != "" {
			s += " Reason: " + strings.TrimRight(op.Reason, ". ") + "."
		}
	} else if out.Reason != "" {
		s += " Reason: " + strings.TrimRight(out.Reason, ". ") + "."
	}
	return s + " " + out.Next
}

func changeSummary(t target, tool string, out DeploymentOutput) string {
	switch {
	case out.Deleted:
		return t.label() + " was deleted. " + out.Next
	case tool == "share_deployment" && out.PreviousAccess == out.Access:
		return fmt.Sprintf("%s already has access %s (%s); nothing was changed. %s", t.label(), out.Access, out.AccessMeaning, out.Next)
	case tool == "share_deployment":
		return fmt.Sprintf("%s changed from %s to %s: it can now be used by %s. %s", t.label(), out.PreviousAccess, out.Access, out.AccessMeaning, out.Next)
	}
	action := "operation"
	if out.Operation != nil {
		action = out.Operation.Action
	}
	return fmt.Sprintf("Started the %s of %s (access %s). It is not finished. %s", action, t.label(), out.Access, out.Next)
}
