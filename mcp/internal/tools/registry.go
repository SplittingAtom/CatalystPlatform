// Package tools registers the MCP tools. Every tool is one upstream REST call
// through the proxy client; none holds state or makes an authorization
// decision (spec D-12, M2).
package tools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Deps are the collaborators every tool shares.
type Deps struct {
	Proxy *proxy.Client
	// Flight is rust-flight's HTTP API (DataFusion engine); nil when the
	// server has none configured, and the DataFusion paths then refuse.
	Flight *proxy.Client
	// CheckSelect refuses anything but one read-only SELECT (CAT-214
	// classifier, ported in CAT-221). It must fail closed.
	CheckSelect func(sql string) error
	// QuerySlots limits concurrent query tools per principal (spec M16);
	// nil means unlimited (tests).
	QuerySlots *limits.QuerySlots
	// OnNamespacesCache reports GET /namespaces cache hits and misses (metrics); optional.
	OnNamespacesCache func(hit bool)
	// PreviewMaxRows caps preview_table (0 means DefaultPreviewMaxRows).
	PreviewMaxRows int
}

func (d Deps) observeNamespacesCache(hit bool) {
	if d.OnNamespacesCache != nil {
		d.OnNamespacesCache(hit)
	}
}

// limited wraps a query tool so it holds one of the caller's query slots
// for the duration of the upstream call.
func limited[In any](d Deps, h handler[In]) handler[In] {
	if d.QuerySlots == nil {
		return h
	}
	return func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, error) {
		sub := principalOf(req)
		if sub == "" {
			// Unreachable behind the gate; fail closed rather than share a bucket.
			return nil, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: "unauthenticated"}
		}
		release, err := d.QuerySlots.Acquire(ctx, sub)
		if errors.Is(err, limits.ErrTooManyQueries) {
			return nil, proxy.TooManyQueries()
		}
		if err != nil {
			return nil, err
		}
		defer release()
		return h(ctx, req, in)
	}
}

// limitedTyped is limited for typed tools.
func limitedTyped[In, Out any](d Deps, h typedHandler[In, Out]) typedHandler[In, Out] {
	if d.QuerySlots == nil {
		return h
	}
	return func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, Out, error) {
		var zero Out
		sub := principalOf(req)
		if sub == "" {
			return nil, zero, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: "unauthenticated"}
		}
		release, err := d.QuerySlots.Acquire(ctx, sub)
		if errors.Is(err, limits.ErrTooManyQueries) {
			return nil, zero, proxy.TooManyQueries()
		}
		if err != nil {
			return nil, zero, err
		}
		defer release()
		return h(ctx, req, in)
	}
}

// principalOf is the sub the introspection gate stamped on the request.
func principalOf(req *mcp.CallToolRequest) string {
	if req == nil || req.Extra == nil || req.Extra.Header == nil {
		return ""
	}
	return req.Extra.Header.Get(introspect.PrincipalHeader)
}

// Register adds every tool to server and returns their names (the metrics
// label set). The SDK lists them sorted by name.
func Register(server *mcp.Server, d Deps) []string {
	r := &registrar{server: server}
	registerEventing(r, d)
	registerEventCatalog(r, d)
	registerDiscovery(r, d)
	registerFeatures(r, d)
	registerQuery(r, d)
	registerDataFusion(r, d)
	registerTopics(r, d)
	nsCache := newNamespacesCache(time.Now) // shared: opening the Explorer and expanding a catalog cost one call
	registerBrowse(r, d, nsCache)
	registerExplorer(r, d, nsCache)
	registerPicker(r, d, nsCache)
	registerLakeQuery(r, d)
	registerPreview(r, d)
	registerStorage(r, d)
	return slices.Clone(r.names)
}

// registrar adds tools to the server and remembers their names.
type registrar struct {
	server *mcp.Server
	names  []string
}

// handler is a tool body: typed input in, tool result or JSON-RPC error out.
type handler[In any] func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, error)

// toolSpec is the frozen identity of one tool plus its input defaults.
type toolSpec struct {
	name        string
	description string
	annotations *mcp.ToolAnnotations
	defaults    map[string]any
}

func add[In any](r *registrar, spec toolSpec, h handler[In]) {
	schema, err := jsonschema.For[In](nil)
	if err != nil {
		panic(fmt.Sprintf("tool %s: input schema: %v", spec.name, err))
	}
	relaxLikePydantic(schema)
	for key, value := range spec.defaults {
		prop, ok := schema.Properties[key]
		if !ok {
			panic(fmt.Sprintf("tool %s: default for unknown property %q", spec.name, key))
		}
		raw, err := json.Marshal(value)
		if err != nil {
			panic(fmt.Sprintf("tool %s: default %q: %v", spec.name, key, err))
		}
		prop.Default = raw
	}
	tool := &mcp.Tool{
		Name:        spec.name,
		Description: spec.description,
		Annotations: spec.annotations,
		InputSchema: schema,
	}
	mcp.AddTool(r.server, tool, func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, any, error) {
		res, err := h(ctx, req, in)
		return res, nil, err
	})
	r.names = append(r.names, spec.name)
}

// relaxLikePydantic aligns the generated schema with what the Python server
// accepted: unknown arguments are ignored rather than rejected, and a
// required argument (Go slice/map types generate ["null", T]) is not nullable.
func relaxLikePydantic(schema *jsonschema.Schema) {
	schema.AdditionalProperties = nil
	for _, name := range schema.Required {
		prop := schema.Properties[name]
		if prop == nil || len(prop.Types) == 0 {
			continue
		}
		var kept []string
		for _, t := range prop.Types {
			if t != "null" {
				kept = append(kept, t)
			}
		}
		if len(kept) == 1 {
			prop.Type, prop.Types = kept[0], nil
		} else {
			prop.Types = kept
		}
	}
}

// The three annotation sets of the Python server, emitted with all four
// hints explicit so the objects match byte for byte.
func readOnly() *mcp.ToolAnnotations { return annotations(true, false, true) }
func additive() *mcp.ToolAnnotations { return annotations(false, false, false) }
func lakeSQL() *mcp.ToolAnnotations  { return annotations(false, true, false) }

func annotations(readOnlyHint, destructiveHint, idempotentHint bool) *mcp.ToolAnnotations {
	destructive, openWorld := destructiveHint, false
	return &mcp.ToolAnnotations{
		ReadOnlyHint:    readOnlyHint,
		DestructiveHint: &destructive,
		IdempotentHint:  idempotentHint,
		OpenWorldHint:   &openWorld,
	}
}

// path builds an upstream path from argument values, turning a segment that
// would change the route into -32602 before any upstream call.
func path(argument string, segments ...string) (string, error) {
	p, err := proxy.Path(segments...)
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams(argument + " contains characters that are not allowed in an identifier")
	}
	return p, err
}

func invalidParams(message string) error {
	return &jsonrpc.Error{Code: jsonrpc.CodeInvalidParams, Message: message}
}

// rawObject returns the argument's original JSON bytes, so free-form objects
// reach the API with their key order and number forms intact (the SDK may
// re-encode arguments through a Go map when it applies defaults). Absent or
// null yields fallback.
func rawObject(req *mcp.CallToolRequest, key string, fallback json.RawMessage) json.RawMessage {
	if req == nil || req.Params == nil || len(req.Params.Arguments) == 0 {
		return fallback
	}
	var args map[string]json.RawMessage
	if err := json.Unmarshal(req.Params.Arguments, &args); err != nil {
		return fallback
	}
	v, ok := args[key]
	if !ok || string(v) == "null" {
		return fallback
	}
	return v
}

// emptyObject is Python's `filters or {}` fallback.
func emptyObject() json.RawMessage { return json.RawMessage(`{}`) }
