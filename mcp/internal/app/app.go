// Package app embeds the MCP App templates (spec M11, M19). catalyst-mcp
// serves the Lakehouse Explorer (CAT-230/231), the Lakehouse Picker (CAT-241),
// Lake Query (CAT-242) and Storage (CAT-248); foundry-mcp serves the Workspace
// Picker (WS 79b07e43), Cluster Stats and Containers (CAT-248) and Runtimes
// (CAT-249) and the Application Picker (CAT-250). Each dist/*.html is the single-file build of mcp/app; its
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

// StorageURI is the Catalyst Storage dashboard's template resource (CAT-248).
const StorageURI = "ui://catalyst/storage"

// ClusterStatsURI is the Foundry Cluster Stats dashboard's template resource
// (CAT-248), served by foundry-mcp only.
const ClusterStatsURI = "ui://foundry/cluster-stats"

// ContainersURI is the Foundry Containers app's template resource (CAT-248),
// served by foundry-mcp only.
const ContainersURI = "ui://foundry/containers"

// RuntimesURI is the Foundry Runtimes app's template resource (CAT-249),
// served by foundry-mcp only.
const RuntimesURI = "ui://foundry/runtimes"

// ApplicationPickerURI is the Foundry Application Picker's template resource
// (CAT-250), served by foundry-mcp only.
const ApplicationPickerURI = "ui://foundry/application-picker"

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

//go:embed dist/storage.html
var storageHTML string

//go:embed dist/foundry-cluster-stats.html
var clusterStatsHTML string

//go:embed dist/foundry-containers.html
var containersHTML string

//go:embed dist/foundry-runtimes.html
var runtimesHTML string

//go:embed dist/application-picker.html
var applicationPickerHTML string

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
	{URI: StorageURI, Name: "storage", Title: "Catalyst Storage",
		Description: "Storage dashboard: the lake's S3 buckets with their tiers, status and routing, and which quality tiers are covered (MCP App).",
		html:        storageHTML, hash: hashOf(storageHTML)},
}

// foundryTemplates are the templates foundry-mcp serves.
var foundryTemplates = []Template{
	{URI: WorkspacePickerURI, Name: "workspace-picker", Title: "Workspace Picker",
		Description: "Compact tree of your Foundry workspaces, their projects and the applications deployed in each; clicking an item inserts its identifier into the chat composer (MCP App).",
		html:        workspacePickerHTML, hash: hashOf(workspacePickerHTML)},
	{URI: ClusterStatsURI, Name: "cluster-stats", Title: "Foundry Cluster Stats",
		Description: "Cluster dashboard: node health, CPU and memory in use against the cluster total, and Runtime volumes, with refresh (MCP App).",
		html:        clusterStatsHTML, hash: hashOf(clusterStatsHTML)},
	{URI: ContainersURI, Name: "containers", Title: "Foundry Containers",
		Description: "The Container catalog a Runtime can be provisioned from: status, supported Runtime types and ports, with filter and details (MCP App).",
		html:        containersHTML, hash: hashOf(containersHTML)},
	{URI: RuntimesURI, Name: "runtimes", Title: "Foundry Runtimes",
		Description: "The deployed Runtimes of a Foundry workspace with status, live CPU and memory use, and start/stop controls (MCP App).",
		html:        runtimesHTML, hash: hashOf(runtimesHTML)},
	{URI: ApplicationPickerURI, Name: "application-picker", Title: "Application Picker",
		Description: "Every Foundry application deployed in your workspaces, each with its logo and name; clicking a ready application opens it in a new browser tab (MCP App).",
		html:        applicationPickerHTML, hash: hashOf(applicationPickerHTML)},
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
