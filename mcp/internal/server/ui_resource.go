package server

import (
	"context"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// contentHashKey carries the template's SHA-256 so hosts that pin templates
// (Kobe's drift check) can compare without re-reading (spec M6).
const contentHashKey = "io.splittingatom/contentHash"

// uiExtension is the MCP Apps extension capability (spec M12).
const uiExtension = "io.modelcontextprotocol/ui"

// templateUIMeta is the static _meta.ui hosts review at pin time (spec M11):
// csp and permissions omitted, so the host applies its restrictive default
// (no network, no frames); no border.
func templateUIMeta() map[string]any {
	return map[string]any{"prefersBorder": false}
}

// registerUIResource serves the Lakehouse Explorer template. Resources are
// templates only (spec M13): nothing else is listed or readable, and a read
// of any other URI is resource-not-found (-32602).
func registerUIResource(server *mcp.Server) {
	server.AddResource(&mcp.Resource{
		URI:         app.URI,
		Name:        "lakehouse-explorer",
		Title:       "Lakehouse Explorer",
		Description: "Interactive tree of the lake's catalogs, namespaces, tables and views (MCP App).",
		MIMEType:    app.MIMEType,
		Meta:        mcp.Meta{"ui": templateUIMeta()},
	}, readUITemplate)
}

func readUITemplate(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
	if req.Params == nil || req.Params.URI != app.URI {
		uri := ""
		if req.Params != nil {
			uri = req.Params.URI
		}
		return nil, mcp.ResourceNotFoundError(uri)
	}
	hash := app.ContentHash()
	return &mcp.ReadResourceResult{
		Meta: mcp.Meta{contentHashKey: hash},
		Contents: []*mcp.ResourceContents{{
			URI:      app.URI,
			MIMEType: app.MIMEType,
			Text:     app.HTML(),
			Meta:     mcp.Meta{"ui": templateUIMeta(), contentHashKey: hash},
		}},
	}, nil
}
