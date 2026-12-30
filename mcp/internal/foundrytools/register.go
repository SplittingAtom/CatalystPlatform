// Package foundrytools registers foundry-mcp's tools. Like the catalyst-mcp
// tools, every tool proxies the Foundry compute service through the proxy
// client and makes no authorization decision of its own (spec D-12): the
// caller's credential travels upstream and compute decides what it may see.
// The workspace_ref argument only narrows what compute already returned.
//
// This package holds the Foundry read tools (F1/F2/WS 79b07e43): workspaces,
// Projects, Runtimes, logs, metrics, Containers, capacity and quota, plus the
// Workspace Picker MCP App's launch tool; and the Phase 2 mutation tools (F4):
// start, stop, hibernate and create a Runtime, registered only with
// EnableMutations and held to MutationSlots and MutationRate per principal.
// There is no run_workload: Workloads are Runtimes and compute has no run
// endpoint (contract §11.3).
//
// The task tools (CAT-393, tasks.go) deploy, test, share, update and delete
// models and applications by project and name; their model half calls the
// Model Serving control plane (Deps.Serving) with the same credential.
//
// Foundry Agents are out of scope by owner decision (2026-10-23): there is no
// Reactions tool, agent Runtimes are hidden from every Runtime tool, and no
// agent-only field (run state, token usage) is projected.
package foundrytools

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Deps are the collaborators every Foundry tool shares.
type Deps struct {
	// Proxy calls the Foundry compute service.
	Proxy *proxy.Client
	// MutationSlots limits concurrent mutating calls per principal; nil
	// means unlimited (tests).
	MutationSlots *limits.QuerySlots
	// MutationRate limits mutating calls per principal per minute; nil
	// means unlimited (tests).
	MutationRate *limits.WindowLimiter
	// Serving calls the Model Serving control plane, for the model half of
	// the task tools (CAT-393); nil means those tools answer that the server
	// is not connected to it (MCP_FOUNDRY_SERVING_BASE_URL).
	Serving *proxy.Client
	// ServingPublicURL is where deployed models are reached from outside
	// (https://serve.foundry.<domain>); get_deployment builds a model's url
	// from it (MCP_FOUNDRY_SERVING_PUBLIC_URL).
	ServingPublicURL string
	// GitBaseURL is the Forgejo base create_runtime builds a Project's clone
	// URL from (MCP_FOUNDRY_GIT_BASE_URL).
	GitBaseURL string
	// AppsBaseDomain is the domain application Runtimes serve under;
	// get_app_url builds https://<subdomain>.<AppsBaseDomain>
	// (MCP_FOUNDRY_APPS_BASE_DOMAIN).
	AppsBaseDomain string
	// Icons fetches application favicons in-cluster for the Application
	// Picker (CAT-250); nil means get_app_icons returns none (tests).
	Icons *IconFetcher
	// EnableMutations registers the mutating tool groups (kill switch,
	// MCP_FOUNDRY_ENABLE_MUTATIONS).
	EnableMutations bool
	// LogTailLines caps the lines a log tool returns.
	LogTailLines int
	// LogMaxBytes caps the bytes a log tool returns.
	LogMaxBytes int64
}

// Register adds the Foundry tools to server and returns their names (for
// the metrics' tool label). The SDK lists them sorted by name.
func Register(server *mcp.Server, d Deps) []string {
	r := &registrar{server: server}
	registerWorkspaces(r, d)
	registerProjects(r, d)
	registerPicker(r, d)
	registerRuntimes(r, d)
	registerRuntimesApp(r, d)
	registerLogs(r, d)
	registerMetrics(r, d)
	registerContainers(r, d)
	registerOpenContainers(r, d)
	registerCapacity(r, d)
	registerClusterStats(r, d)
	registerQuota(r, d)
	registerListDeploys(r, d)
	registerAppURL(r, d)
	registerApplicationPicker(r, d)
	registerGetDeployment(r, d)
	if d.EnableMutations {
		registerLifecycle(r, d)
		registerCreate(r, d)
		registerCreateWorkspace(r, d)
		registerCreateProject(r, d)
		registerWriteProjectFiles(r, d)
		registerDeploys(r, d)
		registerDeleteRuntime(r, d)
		registerUpgradeRuntime(r, d)
		registerUpdateRuntime(r, d)
		registerTaskTools(r, d)
	}
	return slices.Clone(r.names)
}

// registrar adds tools to the server and remembers their names.
type registrar struct {
	server *mcp.Server
	names  []string
}

// typedHandler returns the tool's spec-owned output.
type typedHandler[In, Out any] func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, Out, error)

// toolSpec is the frozen identity of one tool (testdata/foundry-tools-list.json)
// plus input-schema enums the struct tags cannot express.
type toolSpec struct {
	name        string
	description string
	annotations *mcp.ToolAnnotations
	enums       map[string][]string
	// meta is the tool's _meta (only the MCP App launch tool has one).
	meta mcp.Meta
}

func addTyped[In, Out any](r *registrar, spec toolSpec, h typedHandler[In, Out]) {
	schema, err := jsonschema.For[In](nil)
	if err != nil {
		panic(fmt.Sprintf("tool %s: input schema: %v", spec.name, err))
	}
	schema.AdditionalProperties = nil // unknown arguments are ignored, as on catalyst-mcp
	for key, values := range spec.enums {
		prop := enumProperty(schema, key)
		if prop == nil {
			panic(fmt.Sprintf("tool %s: enum for unknown property %q", spec.name, key))
		}
		prop.Enum = make([]any, len(values))
		for i, v := range values {
			prop.Enum[i] = v
		}
	}
	out, err := jsonschema.For[Out](nil)
	if err != nil {
		panic(fmt.Sprintf("tool %s: output schema: %v", spec.name, err))
	}
	tool := &mcp.Tool{Name: spec.name, Description: spec.description, Annotations: spec.annotations,
		InputSchema: schema, OutputSchema: out, Meta: spec.meta}
	mcp.AddTool(r.server, tool, func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, Out, error) {
		res, o, err := h(ctx, req, in)
		var failure toolFailure
		if errors.As(err, &failure) {
			var zero Out
			return nil, zero, failure // SDK: isError, text only
		}
		return res, o, err
	})
	r.names = append(r.names, spec.name)
}

// readOnly is the annotation set of every read tool, with all four hints
// explicit (as catalyst-mcp emits them).
func readOnly() *mcp.ToolAnnotations {
	destructive, openWorld := false, false
	return &mcp.ToolAnnotations{ReadOnlyHint: true, DestructiveHint: &destructive, IdempotentHint: true, OpenWorldHint: &openWorld}
}

// enumProperty finds a property by name; "files[].encoding" reaches into an
// array property's item schema.
func enumProperty(schema *jsonschema.Schema, key string) *jsonschema.Schema {
	if parent, child, nested := strings.Cut(key, "[]."); nested {
		arr := schema.Properties[parent]
		if arr == nil || arr.Items == nil {
			return nil
		}
		return arr.Items.Properties[child]
	}
	return schema.Properties[key]
}
