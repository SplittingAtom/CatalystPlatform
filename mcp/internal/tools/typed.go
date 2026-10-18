package tools

import (
	"context"
	"errors"
	"fmt"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// typedHandler returns the spec-owned output (spec M7). A REST failure is
// returned as a toolFailure error, which the SDK turns into an isError result
// carrying the text block only: structuredContent must match the output
// schema whenever present, so typed tools never send {status_code, detail}.
type typedHandler[In, Out any] func(ctx context.Context, req *mcp.CallToolRequest, in In) (*mcp.CallToolResult, Out, error)

// toolFailure is an API error status surfaced as a tool error.
type toolFailure struct{ text string }

func (f toolFailure) Error() string { return f.text }

// failureFrom turns a REST >= 400 response into a toolFailure with the same
// text block untyped tools return.
func failureFrom(resp proxy.Response) error {
	res := proxy.ToolResult(resp)
	if tc, ok := res.Content[0].(*mcp.TextContent); ok {
		return toolFailure{text: tc.Text}
	}
	return toolFailure{text: fmt.Sprintf("upstream status %d", resp.Status)}
}

// appVisible is the _meta.ui of tools the Lakehouse Explorer may call (spec M10).
func appVisible() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"visibility": []string{"model", "app"}}}
}

func addTyped[In, Out any](r *registrar, spec toolSpec, meta mcp.Meta, h typedHandler[In, Out]) {
	schema, err := jsonschema.For[In](nil)
	if err != nil {
		panic(fmt.Sprintf("tool %s: input schema: %v", spec.name, err))
	}
	relaxLikePydantic(schema)
	out, err := jsonschema.For[Out](nil)
	if err != nil {
		panic(fmt.Sprintf("tool %s: output schema: %v", spec.name, err))
	}
	tool := &mcp.Tool{Name: spec.name, Description: spec.description, Annotations: spec.annotations,
		InputSchema: schema, OutputSchema: out, Meta: meta}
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
