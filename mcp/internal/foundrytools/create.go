// create_runtime: POST /runtimes for a Project in a workspace.
//
// Compute's create route checks the workspaces module permission and the
// caller's quota but not workspace membership, and it attributes the new
// Runtime (secret env injection, a workspace-scoped serving token) to the
// workspace named by the clone URL. So before the POST the tool reads the
// membership-enforced GET /foundry/workspaces/{ref}/runtimes with the
// caller's credential and passes any refusal through unchanged. That read is
// a visibility gate, like fetchRuntime's: the server still makes no
// authorization decision of its own (D-12); compute's answers do.
package foundrytools

import (
	"context"
	"fmt"
	"math"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// createTypes are the only Runtime types create_runtime provisions: agent
// Runtimes are out of this server's scope and model Runtimes belong to the
// serving control plane (contract §11.1).
var createTypes = []string{"development", "application"}

// Input bounds of WorkspaceCreate (models/compute.py:323-429) and the BFF's
// panel rules (instances.py:153-186), checked before anything is sent.
const (
	maxCreateNameRunes = 200
	maxCPUs            = 64
	minMemoryMB        = 128
	maxMemoryMB        = 262144
	minStorageGB       = 1
	maxStorageGB       = 1024
	maxAppCommandRunes = 4000
	maxHealthPathRunes = 512
	maxPort            = 65535
)

var (
	labelPattern     = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,30}$`)
	subdomainPattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
)

type createRuntimeArgs struct {
	WorkspaceRef  string   `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	Name          string   `json:"name" jsonschema:"the Runtime's name, 1-200 characters; without label it is slugged into the label"`
	Type          string   `json:"type" jsonschema:"the Runtime type: development or application"`
	ContainerID   string   `json:"container_id" jsonschema:"the Container to provision from (a UUID from list_containers)"`
	ProjectRef    string   `json:"project_ref" jsonschema:"the project the Runtime belongs to: the repository name within workspace_ref, cloned into the Runtime"`
	Label         string   `json:"label,omitempty" jsonschema:"short label for the Runtime's name (lower case letters, digits and '-', at most 31)"`
	CPUs          *float64 `json:"cpus,omitempty" jsonschema:"CPU cores, more than 0 and at most 64"`
	MemoryMB      *int64   `json:"memory_mb,omitempty" jsonschema:"memory in MiB, 128-262144"`
	StorageGB     *int64   `json:"storage_gb,omitempty" jsonschema:"volume size in GB, 1-1024"`
	Subdomain     string   `json:"subdomain,omitempty" jsonschema:"application only: the app's subdomain"`
	AppCommand    string   `json:"app_command,omitempty" jsonschema:"application only: the command that starts the app (a repo-root foundry.yaml wins)"`
	AppPort       *int64   `json:"app_port,omitempty" jsonschema:"application only: the port the app listens on, 1-65535"`
	AppHealthPath string   `json:"app_health_path,omitempty" jsonschema:"application only: the app's health check path, starting with /"`
	SecretNames   []string `json:"secret_names,omitempty" jsonschema:"application only: names (never values) of Secrets in the application's namespace whose keys become its environment variables, at most 10"`
}

// createRuntimeBody is the POST /runtimes body: an allow-list by
// construction, with no credential field (project_git_token and
// model_pull_token are never sent, contract §11.1).
type createRuntimeBody struct {
	Name            string   `json:"name"`
	Type            string   `json:"type"`
	RuntimeID       string   `json:"runtime_id"`
	CPUs            *float64 `json:"cpus,omitempty"`
	MemoryMB        *int64   `json:"memory_mb,omitempty"`
	StorageGB       *int64   `json:"storage_gb,omitempty"`
	ProjectCloneURL string   `json:"project_clone_url,omitempty"`
	Subdomain       string   `json:"subdomain,omitempty"`
	AppCommand      string   `json:"app_command,omitempty"`
	AppPort         *int64   `json:"app_port,omitempty"`
	AppHealthPath   string   `json:"app_health_path,omitempty"`
	SecretNames     []string `json:"secret_names,omitempty"`
}

// CreateRuntimeOutput is create_runtime's structuredContent.
type CreateRuntimeOutput struct {
	WorkspaceRef string  `json:"workspace_ref"`
	Runtime      Runtime `json:"runtime" jsonschema:"the new Runtime (status pending or provisioning)"`
}

func registerCreate(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "create_runtime", description: descCreateRuntime, annotations: mutation(false),
		enums: map[string][]string{"type": createTypes}},
		func(ctx context.Context, req *mcp.CallToolRequest, in createRuntimeArgs) (*mcp.CallToolResult, CreateRuntimeOutput, error) {
			body, err := buildCreateBody(in, d.GitBaseURL)
			if err != nil {
				return nil, CreateRuntimeOutput{}, err
			}
			if err := checkMembership(ctx, req, d, in.WorkspaceRef); err != nil {
				return nil, CreateRuntimeOutput{}, err
			}
			rt, err := postRuntime(ctx, req, d, "/runtimes", "/runtimes", body)
			if err != nil {
				return nil, CreateRuntimeOutput{}, err
			}
			out := CreateRuntimeOutput{WorkspaceRef: in.WorkspaceRef, Runtime: rt}
			summary := fmt.Sprintf("Created %s Runtime %s for project %s/%s; status %s.",
				rt.Type, rt.ID, in.WorkspaceRef, in.ProjectRef, rt.Status)
			if len(rt.SecretNames) > 0 {
				summary += fmt.Sprintf(" It starts once these Secrets exist in namespace %s: %s.",
					rt.SecretNamespace, strings.Join(rt.SecretNames, ", "))
			}
			return textResult(summary, out), out, nil
		})
}

// checkMembership reads the membership-enforced workspace Runtime list with
// the caller's credential (a non-member gets compute's 403) and discards it.
// Its failure is returned exactly as getJSON shapes every upstream failure.
func checkMembership(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef string) error {
	p, err := workspaceRuntimesPath(workspaceRef)
	if err != nil {
		return err
	}
	_, err = getJSON(ctx, req, d, p, routeWorkspaceRuntimes)
	return err
}

// buildCreateBody validates the arguments and builds the upstream body.
func buildCreateBody(in createRuntimeArgs, gitBase string) (createRuntimeBody, error) {
	if err := checkCreateIdentity(in); err != nil {
		return createRuntimeBody{}, err
	}
	if err := checkCreateSizing(in); err != nil {
		return createRuntimeBody{}, err
	}
	if err := checkCreateApp(in); err != nil {
		return createRuntimeBody{}, err
	}
	if len(in.SecretNames) > 0 && in.Type != "application" {
		return createRuntimeBody{}, invalidParams("secret_names applies to applications only")
	}
	if err := checkSecretNames(in.SecretNames); err != nil {
		return createRuntimeBody{}, err
	}
	name, err := createName(in)
	if err != nil {
		return createRuntimeBody{}, err
	}
	body := createRuntimeBody{Name: name, Type: in.Type, RuntimeID: in.ContainerID,
		CPUs: in.CPUs, MemoryMB: in.MemoryMB, StorageGB: in.StorageGB,
		Subdomain: in.Subdomain, AppCommand: strings.TrimSpace(in.AppCommand), AppPort: in.AppPort,
		AppHealthPath:   strings.TrimSpace(in.AppHealthPath),
		SecretNames:     in.SecretNames,
		ProjectCloneURL: projectCloneURL(gitBase, in.WorkspaceRef, in.ProjectRef)}
	if gitBase == "" {
		return createRuntimeBody{}, toolFailure{text: "create_runtime is not configured with a Git base URL; no Runtime can be created"}
	}
	return body, nil
}

func checkCreateIdentity(in createRuntimeArgs) error {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return err
	}
	if !slices.Contains(createTypes, in.Type) {
		return invalidParams("type must be development or application (agent and model Runtimes cannot be created here)")
	}
	if !validUUID(in.ContainerID) {
		return invalidParams("container_id is not a Container id (a lower-case UUID as list_containers returns it)")
	}
	if in.ProjectRef == "" {
		return invalidParams("project_ref is required: a Runtime created here belongs to a project (the repository name within workspace_ref)")
	}
	if err := checkRepoRef(in.ProjectRef); err != nil {
		return err
	}
	if in.Label != "" && !labelPattern.MatchString(in.Label) {
		return invalidParams("label must be lower case letters, digits and '-', starting with a letter or digit, at most 31 characters")
	}
	return nil
}

func checkCreateSizing(in createRuntimeArgs) error {
	if c := in.CPUs; c != nil && (math.IsNaN(*c) || *c <= 0 || *c > maxCPUs) {
		return invalidParams("cpus must be more than 0 and at most 64")
	}
	if m := in.MemoryMB; m != nil && (*m < minMemoryMB || *m > maxMemoryMB) {
		return invalidParams("memory_mb must be between 128 and 262144")
	}
	if s := in.StorageGB; s != nil && (*s < minStorageGB || *s > maxStorageGB) {
		return invalidParams("storage_gb must be between 1 and 1024")
	}
	return nil
}

func checkCreateApp(in createRuntimeArgs) error {
	if in.Subdomain != "" && !subdomainPattern.MatchString(in.Subdomain) {
		return invalidParams("subdomain must be lower case letters, digits and '-', not starting or ending with '-', at most 63 characters")
	}
	if utf8.RuneCountInString(strings.TrimSpace(in.AppCommand)) > maxAppCommandRunes {
		return invalidParams("app_command must be at most 4000 characters")
	}
	if p := in.AppPort; p != nil && (*p < 1 || *p > maxPort) {
		return invalidParams("app_port must be between 1 and 65535")
	}
	if h := strings.TrimSpace(in.AppHealthPath); h != "" && (!strings.HasPrefix(h, "/") || utf8.RuneCountInString(h) > maxHealthPathRunes) {
		return invalidParams("app_health_path must start with / and be at most 512 characters")
	}
	return nil
}

// createName is the Runtime's name by the portal's rule (<tag>--<label>,
// the label or else the name cleaned and slugged) so the Runtime shows on
// the Project page.
func createName(in createRuntimeArgs) (string, error) {
	name := cleanLine(in.Name, math.MaxInt32)
	if name == "" || utf8.RuneCountInString(name) > maxCreateNameRunes {
		return "", invalidParams("name must be 1-200 characters")
	}
	label := in.Label
	if label == "" {
		label = name
	}
	full := projectRuntimeName(in.WorkspaceRef, in.ProjectRef, label)
	if utf8.RuneCountInString(full) > maxCreateNameRunes {
		return "", invalidParams("the project Runtime name (<workspace>-<project>--<label>) would exceed 200 characters; use a shorter label")
	}
	return full, nil
}
