package tools

import (
	"context"
	"encoding/json"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

type describeTableArgs struct {
	Namespace string `json:"namespace"`
	TableName string `json:"table_name"`
}

// Column is one column of describe_table's output (spec M7).
type Column struct {
	Name     string `json:"name"`
	Type     string `json:"type"`
	Nullable bool   `json:"nullable"`
	Doc      string `json:"doc,omitempty"`
}

// DescribeTableOutput is describe_table's structuredContent (spec M7).
type DescribeTableOutput struct {
	Identifier string   `json:"identifier" jsonschema:"catalog.namespace.table"`
	Columns    []Column `json:"columns"`
}

// describeOutput maps GET /tables/{ns}/{t}/schema ({table, schema: [...]}).
func describeOutput(body []byte, fallbackIdentifier string) (DescribeTableOutput, error) {
	var rest struct {
		Table  string   `json:"table"`
		Schema []Column `json:"schema"`
	}
	if err := json.Unmarshal(body, &rest); err != nil {
		return DescribeTableOutput{}, toolFailure{text: "unexpected schema response"}
	}
	ident := rest.Table
	if ident == "" {
		ident = fallbackIdentifier
	}
	columns := rest.Schema
	if columns == nil {
		columns = []Column{}
	}
	return DescribeTableOutput{Identifier: ident, Columns: columns}, nil
}

func registerDiscovery(s *registrar, d Deps) {
	add(s, toolSpec{name: "list_namespaces", description: descListNamespaces, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/namespaces", Route: "/namespaces"})
		})

	add(s, toolSpec{name: "list_tables", description: descListTables, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/tables", Route: "/tables"})
		})

	// Typed per spec M7: structuredContent is {identifier, columns}; the text
	// block stays the REST body the Python server returned.
	addTyped(s, toolSpec{name: "describe_table", description: descDescribeTable, annotations: readOnly()}, appVisible(),
		func(ctx context.Context, req *mcp.CallToolRequest, in describeTableArgs) (*mcp.CallToolResult, DescribeTableOutput, error) {
			catalog, namespace, err := splitNamespace("namespace", in.Namespace)
			if err != nil {
				return nil, DescribeTableOutput{}, err
			}
			if err := checkIdentifiers([2]string{"table_name", in.TableName}); err != nil {
				return nil, DescribeTableOutput{}, err
			}
			p, err := path("namespace/table_name", "tables", catalog+"."+namespace, in.TableName, "schema")
			if err != nil {
				return nil, DescribeTableOutput{}, err
			}
			resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodGet, Path: p, Route: "/tables/{namespace}/{table_name}/schema"})
			if err != nil {
				return nil, DescribeTableOutput{}, err
			}
			if resp.Status >= 400 {
				return nil, DescribeTableOutput{}, failureFrom(resp)
			}
			out, err := describeOutput(resp.Body, catalog+"."+namespace+"."+in.TableName)
			if err != nil {
				return nil, DescribeTableOutput{}, err
			}
			return proxy.ToolResult(resp), out, nil
		})
}
