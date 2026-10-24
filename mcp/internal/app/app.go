// Package app embeds the MCP App templates (spec M11, M19). catalyst-mcp
// serves the Lakehouse Explorer (CAT-230/231), the Lakehouse Picker (CAT-241)
// and Lake Query (CAT-242); foundry-mcp serves the Workspace Picker (WS
// 79b07e43). Each dist/*.html is the single-file build of mcp/app; its
// SHA-256 is computed from the embedded bytes, so the hash surfaced in
// resources/read can never drift from what is served.
package app

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
)

// URI is the Explorer's template resource.
const URI = "ui://catalyst/lakehouse-explorer"

// PickerURI is the Lakehouse Picker's template resource (CAT-241).
const PickerURI = "ui://catalyst/lakehouse-picker"

// QueryURI is the Lake Query app's template resource (CAT-242).
const QueryURI = "ui://catalyst/lake-query"

// WorkspacePickerURI is the Foundry Workspace Picker's template resource
// (WS 79b07e43), served by foundry-mcp only.
const WorkspacePickerURI = "ui://foundry/workspace-picker"

// MIMEType is the MCP Apps HTML profile.
const MIMEType = "text/html;profile=mcp-app"

//go:embed dist/lakehouse-explorer.html
var html string

//go:embed dist/lakehouse-picker.html
var pickerHTML string

//go:embed dist/lake-query.html
var queryHTML string

//go:embed dist/workspace-picker.html
var workspacePickerHTML string

// Template is one embedded MCP App: its resource identity and content.
type Template struct {
	URI         string
	Name        string
	Title       string
	Description string
	html        string
	hash        string
}

// HTML returns the embedded template.
func (t Template) HTML() string { return t.html }

// ContentHash is the template's SHA-256 (hex).
func (t Template) ContentHash() string { return t.hash }

func hashOf(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

var templates = []Template{
	{URI: URI, Name: "lakehouse-explorer", Title: "Lakehouse Explorer",
		Description: "Interactive tree of the lake's catalogs, namespaces, tables and views (MCP App).",
		html:        html, hash: hashOf(html)},
	{URI: PickerURI, Name: "lakehouse-picker", Title: "Lakehouse Picker",
		Description: "Compact tree of the lake's catalogs, namespaces, tables and views; clicking an item inserts its identifier into the chat composer (MCP App).",
		html:        pickerHTML, hash: hashOf(pickerHTML)},
	{URI: QueryURI, Name: "lake-query", Title: "Lake Query",
		Description: "SQL editor and results panel over the lake's read-only query path (MCP App).",
		html:        queryHTML, hash: hashOf(queryHTML)},
}

// foundryTemplates are the templates foundry-mcp serves.
var foundryTemplates = []Template{
	{URI: WorkspacePickerURI, Name: "workspace-picker", Title: "Workspace Picker",
		Description: "Compact tree of your Foundry workspaces, their projects and the applications deployed in each; clicking an item inserts its identifier into the chat composer (MCP App).",
		html:        workspacePickerHTML, hash: hashOf(workspacePickerHTML)},
}

// Templates lists every template catalyst-mcp serves, in registration order.
func Templates() []Template { return append([]Template(nil), templates...) }

// FoundryTemplates lists every template foundry-mcp serves.
func FoundryTemplates() []Template { return append([]Template(nil), foundryTemplates...) }

// Lookup returns the template at uri from either server's set, or false when
// nothing is served there. Which server actually registers a template is the
// server's Identity; this only answers "is uri a content-addressed template".
func Lookup(uri string) (Template, bool) {
	for _, set := range [][]Template{templates, foundryTemplates} {
		for _, t := range set {
			if t.URI == uri {
				return t, true
			}
		}
	}
	return Template{}, false
}

// HTML returns the embedded Explorer template.
func HTML() string { return html }

// ContentHash is the Explorer template's SHA-256 (hex).
func ContentHash() string { return templates[0].hash }
