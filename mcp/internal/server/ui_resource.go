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

// registerUIResources serves the given MCP App templates (catalyst-mcp: the
// Explorer, Picker and Lake Query; foundry-mcp: the Workspace Picker).
// Resources are templates only (spec M13): nothing else is listed or
// readable, and a read of any other URI, including another server's
// template, is resource-not-found (-32602).
func registerUIResources(server *mcp.Server, templates []app.Template) {
	for _, tpl := range templates {
		server.AddResource(&mcp.Resource{
			URI:         tpl.URI,
			Name:        tpl.Name,
			Title:       tpl.Title,
			Description: tpl.Description,
			MIMEType:    app.MIMEType,
			Meta:        mcp.Meta{"ui": templateUIMeta()},
		}, readUITemplate(tpl))
	}
}

// readUITemplate serves exactly tpl: the SDK routes a read to the handler
// registered for that URI, and the handler re-checks the URI so a template
// is never served under another name.
func readUITemplate(tpl app.Template) mcp.ResourceHandler {
	return func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		uri := ""
		if req.Params != nil {
			uri = req.Params.URI
		}
		if uri != tpl.URI {
			return nil, mcp.ResourceNotFoundError(uri)
		}
		hash := tpl.ContentHash()
		return &mcp.ReadResourceResult{
			Meta: mcp.Meta{contentHashKey: hash},
			Contents: []*mcp.ResourceContents{{
				URI:      tpl.URI,
				MIMEType: app.MIMEType,
				Text:     tpl.HTML(),
				Meta:     mcp.Meta{"ui": templateUIMeta(), contentHashKey: hash},
			}},
		}, nil
	}
}
