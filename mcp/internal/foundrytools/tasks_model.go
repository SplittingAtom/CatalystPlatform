// The model half of the task tools: the serving control plane's routes
// (docs/workspaces/model-serving.md).
package foundrytools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	maxModelPathRunes  = 1024
	maxModelRefRunes   = 128 // the registration route's own bound
	maxSignatureBytes  = 64 << 10
	maxTestRecords     = 100 // the test route's own bound
	routeModel         = "/workspaces/{ws}/projects/{project}/models/{slug}"
	routeRegistrations = routeModel + "/registrations"
	routeModelDeploy   = routeModel + "/deployment"
)

// modelPath is the serving route of the model, plus suffix.
func modelPath(t target, suffix ...string) (string, error) {
	p, err := proxy.Path(append([]string{"workspaces", t.workspace, "projects", t.project, "models", t.name}, suffix...)...)
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams("workspace_ref, project_ref or name contains characters that are not allowed in an identifier")
	}
	return p, err
}

// modelInfo is what serving says about a model: nothing, a registered model
// with no deployment, or one with its deployment.
type modelInfo struct {
	registered bool
	deployment map[string]any
	versions   []any
}

// access is the deployment's access in one word; public wins, as it does in
// the router. A deployment without a recorded access is reported as unknown.
func (m modelInfo) access() string {
	if m.deployment == nil {
		return ""
	}
	if token(m.deployment, "auth_mode") == "public" {
		return "public"
	}
	if a := token(m.deployment, "access"); a != "" {
		return a
	}
	return "unknown"
}

// shared is true unless the deployment is known to be private: when in
// doubt, the tools that need approval are the ones that may act.
func (m modelInfo) shared() bool { return m.deployment != nil && m.access() != "private" }

// fetchModel reads the model with the caller's credential. A project the
// caller cannot read is serving's 403, passed on in plain words.
func fetchModel(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target) (modelInfo, error) {
	p, err := modelPath(t)
	if err != nil {
		return modelInfo{}, err
	}
	resp, err := servingOf(d).send(ctx, req, http.MethodGet, p, routeModel, nil)
	if err != nil {
		return modelInfo{}, err
	}
	if resp.Status == http.StatusNotFound {
		return modelInfo{}, nil
	}
	if resp.Status >= 400 {
		return modelInfo{}, refused("Reading "+t.label(), resp, projectAccessAdvice(t, resp.Status))
	}
	obj, err := decodeAnswer(resp, "Model Serving")
	if err != nil {
		return modelInfo{}, err
	}
	info := modelInfo{registered: true}
	info.deployment, _ = obj["deployment"].(map[string]any)
	info.versions, _ = obj["versions"].([]any)
	return info, nil
}

func projectAccessAdvice(t target, status int) string {
	if status == http.StatusForbidden {
		return fmt.Sprintf("You need access to project %s/%s: check workspace_ref and project_ref with list_projects, or ask a workspace admin to add you. Nothing was changed.",
			t.workspace, t.project)
	}
	return ""
}

// describeModel fills out from the model's deployment.
func describeModel(d Deps, t target, info modelInfo) DeploymentOutput {
	out := t.output()
	if info.deployment == nil {
		return out
	}
	dep := info.deployment
	out.Exists = true
	out.Access, out.Shared = info.access(), info.shared()
	out.AccessMeaning = accessMeaning(t, out.Access)
	switch status := token(dep, "status"); status {
	case "deploying", "promoting":
		out.State = stateDeploying
	case "healthy":
		out.State = stateRunning
	case "failed", "stopped":
		out.State = status
	default:
		out.State = status
	}
	out.Health = token(dep, "status")
	if out.State == stateFailed || out.State == stateStopped {
		out.Reason = cleanReason(textOf(dep, "status_message"))
	}
	if active, _ := dep["active_version_id"].(string); active != "" {
		for _, v := range info.versions {
			if row, ok := v.(map[string]any); ok && row["id"] == active {
				if n := integer(row, "version"); n != nil {
					out.Serving = fmt.Sprintf("v%d", *n)
				}
			}
		}
	}
	out.EndpointPath = "/" + t.workspace + "/" + t.project + "/" + t.name
	if d.ServingPublicURL != "" {
		out.URL = d.ServingPublicURL + out.EndpointPath
	}
	return out
}

func textOf(m map[string]any, key string) string {
	s, _ := m[key].(string)
	return s
}

// modelStatus is get_deployment for a model.
func modelStatus(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, operationID string) (DeploymentOutput, error) {
	info, err := fetchModel(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	out := describeModel(d, t, info)
	if !info.registered {
		if operationID != "" {
			return DeploymentOutput{}, toolFailure{text: fmt.Sprintf("%s does not exist, so it has no operation %s. Check the name, or deploy it with deploy_model.", t.label(), operationID)}
		}
		return out, nil
	}
	op, err := modelOperation(ctx, req, d, t, info, operationID)
	if err != nil {
		return DeploymentOutput{}, err
	}
	out.Operation = op
	if op != nil && !op.Done {
		out.State = stateDeploying
	}
	return out, nil
}

// modelOperation is the registration asked for, or the model's latest
// operation: its newest registration, unless a rollback or promote was
// started after that registration ended.
func modelOperation(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, info modelInfo, operationID string) (*Operation, error) {
	if operationID != "" {
		p, err := modelPath(t, "registrations", operationID)
		if err != nil {
			return nil, err
		}
		resp, err := servingOf(d).send(ctx, req, http.MethodGet, p, routeRegistrations+"/{id}", nil)
		if err != nil {
			return nil, err
		}
		if resp.Status >= 400 {
			return nil, refused("Reading operation "+operationID+" of "+t.label(), resp,
				"Call get_deployment without operation_id to see the latest operation.")
		}
		obj, err := decodeAnswer(resp, "Model Serving")
		if err != nil {
			return nil, err
		}
		return registrationOperation(obj), nil
	}
	reg, err := listFirst(ctx, req, d, t, "registrations", routeRegistrations, "registrations")
	if err != nil {
		return nil, err
	}
	var hist map[string]any
	if info.deployment != nil {
		if hist, err = listFirst(ctx, req, d, t, "deployment/history", routeModelDeploy+"/history", "history"); err != nil {
			return nil, err
		}
	}
	switch {
	case reg == nil && hist == nil:
		return nil, nil
	case hist == nil:
		return registrationOperation(reg), nil
	case reg == nil:
		return historyOperation(hist), nil
	}
	if op := registrationOperation(reg); !op.Done || !startedAfter(hist, reg) {
		return op, nil
	}
	return historyOperation(hist), nil
}

// listFirst reads a list route of the model and returns its newest row, or
// nil. A list the caller may not read, or that is missing, is no row: the
// model itself was already readable.
func listFirst(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, suffix, route, key string) (map[string]any, error) {
	p, err := modelPath(t, strings.Split(suffix, "/")...)
	if err != nil {
		return nil, err
	}
	resp, err := servingOf(d).send(ctx, req, http.MethodGet, p, route, nil)
	if err != nil {
		if isCancelled(ctx, err) {
			return nil, err
		}
		return nil, nil
	}
	if resp.Status >= 400 {
		return nil, nil
	}
	var obj map[string][]map[string]any
	if json.Unmarshal(resp.Body, &obj) != nil || len(obj[key]) == 0 {
		return nil, nil
	}
	return obj[key][0], nil
}

// startedAfter reports whether the history row began after the registration
// ended: it then belongs to a later rollback or promote, not to it.
func startedAfter(hist, reg map[string]any) bool {
	started, err1 := time.Parse(time.RFC3339Nano, textOf(hist, "started_at"))
	finished, err2 := time.Parse(time.RFC3339Nano, textOf(reg, "finished_at"))
	return err1 == nil && err2 == nil && started.After(finished)
}

func registrationOperation(reg map[string]any) *Operation {
	op := &Operation{Action: "deploy", Commit: text(reg, "commit", 64)}
	if id, _ := reg["id"].(string); validUUID(id) {
		op.ID = id
	}
	if n := integer(reg, "version"); n != nil {
		op.Version = fmt.Sprintf("v%d", *n)
	}
	switch status := token(reg, "status"); status {
	case "validating":
		op.Status, op.Step = "running", "validating"
	case "deploying":
		op.Status, op.Step = "running", "starting"
	case "healthy", "registered":
		op.Status, op.Done = "succeeded", true
	default: // failed, and anything this server does not know
		op.Status, op.Done = "failed", true
		op.Step = token(reg, "failed_step")
		if op.Step == "deploying" {
			op.Step = "starting"
		}
		op.Reason = cleanReason(textOf(reg, "message"))
		if op.Reason == "" {
			op.Reason = "Model Serving gave no reason (status " + status + ")."
		}
	}
	return op
}

func historyOperation(hist map[string]any) *Operation {
	op := &Operation{Action: "deploy"}
	if token(hist, "action") == "rollback" {
		op.Action = "rollback"
	}
	if n := integer(hist, "version"); n != nil {
		op.Version = fmt.Sprintf("v%d", *n)
	}
	switch token(hist, "status") {
	case "succeeded":
		op.Status, op.Done = "succeeded", true
	case "failed", "aborted":
		op.Status, op.Done, op.Step = "failed", true, "starting"
		op.Reason = cleanReason(textOf(hist, "message"))
		if token(hist, "status") == "aborted" {
			op.Reason = strings.TrimSpace(op.Reason + " The version that was serving before is still serving.")
		}
	default:
		op.Status, op.Step = "running", "starting"
	}
	return op
}

// modelSource is where deploy_model and release_update read the model from.
type modelSource struct{ path, ref, profile, signature string }

func (s modelSource) body(t target, access string) (map[string]any, error) {
	path := s.path
	if path == "" {
		path = "models/" + t.name + "/model.tar.gz"
	}
	if utf8.RuneCountInString(path) > maxModelPathRunes {
		return nil, invalidParams("path must be at most 1024 characters")
	}
	if err := checkFilePath(path); err != nil {
		return nil, invalidParams("path must be the model file's path inside the project, such as models/" + t.name + "/model.tar.gz: relative, with no '.' or '..' segment and no backslash")
	}
	body := map[string]any{"path": path, "access": access}
	if s.ref != "" {
		if err := checkDeployRef(s.ref); err != nil {
			return nil, err
		}
		if utf8.RuneCountInString(s.ref) > maxModelRefRunes {
			return nil, invalidParams("ref must be at most 128 characters for a model")
		}
		body["ref"] = s.ref
	}
	if s.profile != "" {
		ok := false
		for _, p := range resourceProfiles {
			ok = ok || p == s.profile
		}
		if !ok {
			return nil, invalidParams("resource_profile must be small, medium or large")
		}
		body["resource_profile"] = s.profile
	}
	if s.signature != "" {
		if len(s.signature) > maxSignatureBytes {
			return nil, invalidParams("signature must be at most 64 KiB")
		}
		body["signature"] = s.signature
	}
	return body, nil
}

// deployModel registers the file at a commit and deploys it. Private (not
// release): a new deployment is created private by the registration itself,
// and a shared one is refused here and again by serving. Release: only a
// deployment that is already shared.
func deployModel(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, src modelSource, release bool) (DeploymentOutput, error) {
	access, tool := "private", "deploy_model"
	if release {
		access, tool = "workspace", "release_update"
	}
	body, err := src.body(t, access)
	if err != nil {
		return DeploymentOutput{}, err
	}
	info, err := fetchModel(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if release && info.access() == "public" {
		// Serving names a public deployment's access "public"; it is shared
		// either way, so the registration is not pinned to one.
		delete(body, "access")
	}
	switch {
	case !release && info.shared():
		return DeploymentOutput{}, sharedRefusal(t, tool, info.access())
	case release && info.deployment == nil:
		return DeploymentOutput{}, missingRefusal(t, tool)
	case release && !info.shared():
		return DeploymentOutput{}, privateRefusal(t, "deploy_model")
	}
	p, err := modelPath(t, "registrations")
	if err != nil {
		return DeploymentOutput{}, err
	}
	resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
		return servingOf(d).send(ctx, req, http.MethodPost, p, routeRegistrations, body)
	})
	if err != nil {
		return DeploymentOutput{}, err
	}
	if resp.Status >= 400 {
		return DeploymentOutput{}, refused("Deploying "+t.label(), resp, deployModelAdvice(t, resp.Status))
	}
	obj, err := decodeAnswer(resp, "Model Serving")
	if err != nil {
		return DeploymentOutput{}, err
	}
	out := describeModel(d, t, info)
	out.State = stateDeploying
	if !out.Exists {
		out.Access, out.AccessMeaning = access, accessMeaning(t, access)
	}
	out.Operation = registrationOperation(obj)
	out.Next = followNext(t, out.Operation.ID, "Validation and start usually take 1 to 3 minutes.")
	return out, nil
}

func deployModelAdvice(t target, status int) string {
	switch status {
	case http.StatusForbidden:
		return fmt.Sprintf("You need write access to project %s/%s. Ask a workspace admin; nothing was changed.", t.workspace, t.project)
	case http.StatusNotFound:
		return "Check that the branch, tag or commit exists and was pushed to the project, then call the tool again."
	case http.StatusConflict:
		return "If an operation is already running, follow it with get_deployment and deploy again when it is done. If the deployment's access has changed, use the tool the message points to."
	case http.StatusTooManyRequests:
		return "The workspace is at its limit of model deployments. Ask the person which deployment to remove (delete_deployment), then deploy again."
	}
	return ""
}

// followNext is the instruction every started operation ends with.
func followNext(t target, operationID, note string) string {
	id := ""
	if operationID != "" {
		id = " and operation_id=" + operationID
	}
	return strings.TrimSpace(fmt.Sprintf("Call get_deployment with workspace_ref=%s, project_ref=%s, kind=%s, name=%s%s every 10 seconds until operation.done is true. %s",
		t.workspace, t.project, t.kind, t.name, id, note))
}

func rollbackModel(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, version *int64, release bool) (DeploymentOutput, error) {
	tool := "rollback_deployment"
	if release {
		tool = "release_update"
	}
	info, err := fetchModel(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	switch {
	case info.deployment == nil:
		return DeploymentOutput{}, missingRefusal(t, tool)
	case !release && info.shared():
		return DeploymentOutput{}, sharedRefusal(t, tool, info.access())
	case release && !info.shared():
		return DeploymentOutput{}, privateRefusal(t, "rollback_deployment")
	}
	body := map[string]any{}
	if version != nil {
		body["version"] = *version
	}
	p, err := modelPath(t, "deployment", "rollback")
	if err != nil {
		return DeploymentOutput{}, err
	}
	resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
		return servingOf(d).send(ctx, req, http.MethodPost, p, routeModelDeploy+"/rollback", body)
	})
	if err != nil {
		return DeploymentOutput{}, err
	}
	if resp.Status >= 400 {
		return DeploymentOutput{}, refused("Rolling back "+t.label(), resp, rollbackModelAdvice(resp.Status))
	}
	out := describeModel(d, t, info)
	out.State = stateDeploying
	out.Operation = &Operation{Action: "rollback", Status: "running", Step: "starting"}
	if version != nil {
		out.Operation.Version = fmt.Sprintf("v%d", *version)
	}
	out.Next = followNext(t, "", "The version serving now keeps serving until the earlier one is ready.")
	return out, nil
}

func rollbackModelAdvice(status int) string {
	switch status {
	case http.StatusBadRequest, http.StatusNotFound:
		return "Pass version with the number of a valid earlier version, or deploy a new one. Nothing was changed."
	case http.StatusConflict:
		return "Follow the operation already running with get_deployment, then roll back when it is done."
	}
	return ""
}

func shareModel(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, access string) (DeploymentOutput, error) {
	info, err := fetchModel(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if info.deployment == nil {
		return DeploymentOutput{}, missingRefusal(t, "share_deployment")
	}
	out := describeModel(d, t, info)
	previous := out.Access
	if previous != access {
		p, err := modelPath(t, "deployment", "access")
		if err != nil {
			return DeploymentOutput{}, err
		}
		resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
			return servingOf(d).send(ctx, req, http.MethodPut, p, routeModelDeploy+"/access", map[string]any{"access": access})
		})
		if err != nil {
			return DeploymentOutput{}, err
		}
		if resp.Status >= 400 {
			return DeploymentOutput{}, refused("Changing who can use "+t.label(), resp, shareAdvice(resp.Status))
		}
	}
	return shared(t, out, previous, access), nil
}

func shareAdvice(status int) string {
	if status == http.StatusForbidden {
		return "Only the deployment's owner (or a platform admin) can change who may use it. Ask the owner; nothing was changed."
	}
	return ""
}

// shared completes share_deployment's output after the change.
func shared(t target, out DeploymentOutput, previous, access string) DeploymentOutput {
	out.PreviousAccess, out.Access = previous, access
	out.Shared = access != "private"
	out.AccessMeaning = accessMeaning(t, access)
	if out.Shared {
		out.Next = "Tell the person who can now use it. From now on update it with release_update, not with the private deploy tools."
	} else {
		out.Next = "Tell the person it is private again. Update it with the private deploy tools."
	}
	return out
}

// deleteModel removes the deployment, then the model with its versions and
// files. Each step is safe to repeat: a second call finishes what the first
// could not.
func deleteModel(ctx context.Context, req *mcp.CallToolRequest, d Deps, t target, confirm bool) (DeploymentOutput, error) {
	info, err := fetchModel(ctx, req, d, t)
	if err != nil {
		return DeploymentOutput{}, err
	}
	if !info.registered {
		return DeploymentOutput{}, missingRefusal(t, "delete_deployment")
	}
	if !confirm {
		used := "It has no live endpoint."
		if info.deployment != nil {
			used = fmt.Sprintf("Its endpoint is live (access %s: %s) and will stop answering.", info.access(), accessMeaning(t, info.access()))
		}
		return DeploymentOutput{}, toolFailure{text: fmt.Sprintf(
			"Deleting %s removes its endpoint, its keys, every registered version (%d) and their stored files, for good. %s "+
				"The model file in the project's repository is not touched. Nothing was sent. To delete it, call delete_deployment again with confirm=true.",
			t.label(), len(info.versions), used)}
	}
	return guarded(ctx, req, d, func() (DeploymentOutput, error) {
		if info.deployment != nil {
			p, err := modelPath(t, "deployment")
			if err != nil {
				return DeploymentOutput{}, err
			}
			resp, err := servingOf(d).send(ctx, req, http.MethodDelete, p, routeModelDeploy, nil)
			if err != nil {
				return DeploymentOutput{}, err
			}
			if resp.Status >= 400 && resp.Status != http.StatusNotFound {
				return DeploymentOutput{}, refused("Deleting the endpoint of "+t.label(), resp, "")
			}
		}
		p, err := modelPath(t)
		if err != nil {
			return DeploymentOutput{}, err
		}
		resp, err := servingOf(d).send(ctx, req, http.MethodDelete, p, routeModel, nil)
		if err != nil {
			return DeploymentOutput{}, err
		}
		if resp.Status >= 400 && resp.Status != http.StatusNotFound {
			done := "Its endpoint is removed and no longer answers, but its"
			if info.deployment == nil {
				done = "Its"
			}
			return DeploymentOutput{}, refused("Deleting the versions and files of "+t.label(), resp,
				done+" versions and files are not deleted yet. Wait a minute and call delete_deployment again with confirm=true: repeating it is safe and removes what is left.")
		}
		out := t.output()
		out.Deleted = true
		out.Next = "Nothing more to do. deploy_model with the same name creates it again from the project's file."
		return out, nil
	})
}

type testModelArgs struct {
	WorkspaceRef string           `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef   string           `json:"project_ref" jsonschema:"the project: the repository name within workspace_ref"`
	Name         string           `json:"name" jsonschema:"the model's name"`
	Records      []map[string]any `json:"records" jsonschema:"1-100 sample records, each an object of column name to value, as the model's signature names them"`
	Proba        bool             `json:"proba,omitempty" jsonschema:"return class probabilities instead of labels (classifiers only)"`
}

// TestModelOutput is test_model's structuredContent.
type TestModelOutput struct {
	WorkspaceRef string `json:"workspace_ref"`
	ProjectRef   string `json:"project_ref"`
	Name         string `json:"name"`
	Predictions  []any  `json:"predictions" jsonschema:"one per record, in the records' order"`
	Count        int    `json:"count"`
	ModelVersion string `json:"model_version,omitempty" jsonschema:"the version that answered, such as v2"`
	RequestID    string `json:"request_id,omitempty" jsonschema:"finds this call in the inference log"`
	Next         string `json:"next"`
}

func registerTestModel(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "test_model", description: descTestModel, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in testModelArgs) (*mcp.CallToolResult, TestModelOutput, error) {
			t, err := checkTarget(targetArgs{WorkspaceRef: in.WorkspaceRef, ProjectRef: in.ProjectRef, Kind: kindModel, Name: in.Name})
			if err != nil {
				return nil, TestModelOutput{}, err
			}
			if len(in.Records) < 1 || len(in.Records) > maxTestRecords {
				return nil, TestModelOutput{}, invalidParams("records must hold 1 to 100 sample records")
			}
			p, err := modelPath(t, "test")
			if err != nil {
				return nil, TestModelOutput{}, err
			}
			resp, err := guarded(ctx, req, d, func() (proxy.Response, error) {
				return servingOf(d).send(ctx, req, http.MethodPost, p, routeModel+"/test",
					map[string]any{"records": in.Records, "proba": in.Proba})
			})
			if err != nil {
				return nil, TestModelOutput{}, err
			}
			if resp.Status >= 400 {
				return nil, TestModelOutput{}, refused("Testing "+t.label(), resp, testAdvice(t, resp.Status))
			}
			obj, err := decodeAnswer(resp, "Model Serving")
			if err != nil {
				return nil, TestModelOutput{}, err
			}
			preds, ok := obj["predictions"].([]any)
			if !ok {
				return nil, TestModelOutput{}, toolFailure{text: "The model answered without predictions. Call get_deployment to check that it is running, then test again."}
			}
			out := TestModelOutput{WorkspaceRef: t.workspace, ProjectRef: t.project, Name: t.name, Predictions: preds, Count: len(preds),
				ModelVersion: token(obj, "model_version"), RequestID: text(obj, "request_id", 64),
				Next: "If the predictions are right, the model is ready: an application calls it at $CATALYST_SERVING_URL/" +
					t.workspace + "/" + t.project + "/" + t.name + "/infer with header X-API-Key: $CATALYST_SERVING_TOKEN."}
			summary := fmt.Sprintf("%s answered %d prediction(s) from version %s.", t.label(), out.Count, out.ModelVersion)
			return textResult(summary, out), out, nil
		})
}

func testAdvice(t target, status int) string {
	switch status {
	case http.StatusBadRequest, http.StatusUnprocessableEntity:
		return "Fix the records so their columns and types match the model's signature, then call test_model again."
	case http.StatusForbidden:
		return "A private model answers only its owner. Ask the owner to test it, or to share it with share_deployment."
	case http.StatusNotFound:
		return "Deploy it first with deploy_model, or check the name with get_deployment."
	case http.StatusServiceUnavailable, http.StatusGatewayTimeout, http.StatusBadGateway:
		return fmt.Sprintf("Call get_deployment with kind=model and name=%s to see whether it is running, then test again.", t.name)
	}
	return ""
}
