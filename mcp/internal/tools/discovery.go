package tools

import (
	"context"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

type describeTableArgs struct {
	Namespace string `json:"namespace"`
	TableName string `json:"table_name"`
}

func registerDiscovery(s *mcp.Server, d Deps) {
	add(s, toolSpec{name: "list_namespaces", description: descListNamespaces, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/namespaces", Route: "/namespaces"})
		})

	add(s, toolSpec{name: "list_tables", description: descListTables, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/tables", Route: "/tables"})
		})

	add(s, toolSpec{name: "describe_table", description: descDescribeTable, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in describeTableArgs) (*mcp.CallToolResult, error) {
			p, err := path("namespace/table_name", "tables", in.Namespace, in.TableName, "schema")
			if err != nil {
				return nil, err
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: p, Route: "/tables/{namespace}/{table_name}/schema"})
		})
}
