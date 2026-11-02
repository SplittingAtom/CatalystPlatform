package tools

import (
	"context"
	"encoding/json"
	"net/http"
	"net/url"
	"slices"
	"sort"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Descriptions of the spec-owned discovery tools (approved by the owner on
// 2026-10-18; frozen once clients pin them, like the 18 Python ones).
const (
	descListCatalogs          = "List the lake's catalogs, each with its number of namespaces. Start here to browse the lake, then call list_catalog_namespaces."
	descListCatalogNamespaces = "List the namespaces in one catalog. Then call list_namespace_tables(catalog, namespace) to see its tables and views."
	descListNamespaceTables   = "List the tables and views in one namespace, each with its kind (table or view), plus the namespace's quality tier. Use describe_table for a table's columns and preview_table for sample rows."
)

type catalogArgs struct {
	Catalog string `json:"catalog"`
}

type namespaceArgs struct {
	Catalog   string `json:"catalog"`
	Namespace string `json:"namespace"`
}

// CatalogSummary is one catalog in list_catalogs.
type CatalogSummary struct {
	Name           string `json:"name"`
	NamespaceCount int    `json:"namespace_count"`
}

// ListCatalogsOutput is list_catalogs' structuredContent (spec M10).
type ListCatalogsOutput struct {
	Catalogs []CatalogSummary `json:"catalogs"`
}

// NamespaceSummary is one namespace in list_catalog_namespaces.
type NamespaceSummary struct {
	Name string `json:"name"`
}

// ListCatalogNamespacesOutput is list_catalog_namespaces' structuredContent.
type ListCatalogNamespacesOutput struct {
	Catalog    string             `json:"catalog"`
	Namespaces []NamespaceSummary `json:"namespaces"`
}

// LakeObject is one table or view.
type LakeObject struct {
	Name string `json:"name"`
	Kind string `json:"kind" jsonschema:"table or view"`
}

// ListNamespaceTablesOutput is list_namespace_tables' structuredContent. The
// quality tier comes from the namespace listing (owner decision 2026-10-18:
// GET /namespaces carries none).
type ListNamespaceTablesOutput struct {
	Catalog   string       `json:"catalog"`
	Namespace string       `json:"namespace"`
	Quality   string       `json:"quality,omitempty"`
	Objects   []LakeObject `json:"objects"`
}

const (
	kindTable = "table"
	kindView  = "view"
)

func registerBrowse(r *registrar, d Deps, cache *namespacesCache) {
	addTyped(r, toolSpec{name: "list_catalogs", description: descListCatalogs, annotations: readOnly()}, appVisible(),
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, ListCatalogsOutput, error) {
			names, err := namespaces(ctx, req, d, cache)
			if err != nil {
				return nil, ListCatalogsOutput{}, err
			}
			return nil, ListCatalogsOutput{Catalogs: groupCatalogs(names)}, nil
		})

	addTyped(r, toolSpec{name: "list_catalog_namespaces", description: descListCatalogNamespaces, annotations: readOnly()}, appVisible(),
		func(ctx context.Context, req *mcp.CallToolRequest, in catalogArgs) (*mcp.CallToolResult, ListCatalogNamespacesOutput, error) {
			if err := checkIdentifiers([2]string{"catalog", in.Catalog}); err != nil {
				return nil, ListCatalogNamespacesOutput{}, err
			}
			names, err := namespaces(ctx, req, d, cache)
			if err != nil {
				return nil, ListCatalogNamespacesOutput{}, err
			}
			return nil, ListCatalogNamespacesOutput{Catalog: in.Catalog, Namespaces: namespacesOf(names, in.Catalog)}, nil
		})

	addTyped(r, toolSpec{name: "list_namespace_tables", description: descListNamespaceTables, annotations: readOnly()}, appVisible(),
		func(ctx context.Context, req *mcp.CallToolRequest, in namespaceArgs) (*mcp.CallToolResult, ListNamespaceTablesOutput, error) {
			if err := checkIdentifiers([2]string{"catalog", in.Catalog}, [2]string{"namespace", in.Namespace}); err != nil {
				return nil, ListNamespaceTablesOutput{}, err
			}
			return namespaceObjects(ctx, req, d, in)
		})
}

// namespaces returns the caller's "catalog.namespace" names from one cached
// GET /namespaces (never GET /tables/catalog/tree, which walks every table).
func namespaces(ctx context.Context, req *mcp.CallToolRequest, d Deps, cache *namespacesCache) ([]string, error) {
	key := proxy.CredentialKey(req)
	if names, ok := cache.get(key); ok {
		d.observeNamespacesCache(true)
		return names, nil
	}
	d.observeNamespacesCache(false)
	resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/namespaces", Route: "/namespaces"})
	if err != nil {
		return nil, err
	}
	if resp.Status >= 400 {
		return nil, failureFrom(resp)
	}
	var body struct {
		Namespaces []string `json:"namespaces"`
	}
	if err := json.Unmarshal(resp.Body, &body); err != nil {
		return nil, toolFailure{text: "unexpected /namespaces response"}
	}
	names := validNamespaces(body.Namespaces)
	cache.put(key, slices.Clone(names))
	return names, nil
}

// validNamespaces keeps "catalog.namespace" names whose two parts follow the
// identifier rule; anything else from the API is dropped, never shown.
func validNamespaces(names []string) []string {
	out := make([]string, 0, len(names))
	for _, n := range names {
		if c, ns, ok := strings.Cut(n, "."); ok && validIdentifier(c) && validIdentifier(ns) {
			out = append(out, n)
		}
	}
	return out
}

func groupCatalogs(names []string) []CatalogSummary {
	counts := map[string]int{}
	for _, n := range names {
		if catalog, _, ok := strings.Cut(n, "."); ok {
			counts[catalog]++
		}
	}
	out := make([]CatalogSummary, 0, len(counts))
	for c, n := range counts {
		out = append(out, CatalogSummary{Name: c, NamespaceCount: n})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}

func namespacesOf(names []string, catalog string) []NamespaceSummary {
	out := []NamespaceSummary{}
	for _, n := range names {
		if c, ns, ok := strings.Cut(n, "."); ok && c == catalog {
			out = append(out, NamespaceSummary{Name: ns})
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}

// namespaceObjects merges the fast table listing with the namespace's views.
func namespaceObjects(ctx context.Context, req *mcp.CallToolRequest, d Deps, in namespaceArgs) (*mcp.CallToolResult, ListNamespaceTablesOutput, error) {
	tablesPath, _ := path("catalog/namespace", "tables", "catalog", in.Catalog, in.Namespace)
	resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodGet, Path: tablesPath,
		Route: "/tables/catalog/{catalog}/{namespace}", Query: url.Values{"include_snapshots": {"false"}}})
	if err != nil {
		return nil, ListNamespaceTablesOutput{}, err
	}
	if resp.Status >= 400 {
		return nil, ListNamespaceTablesOutput{}, failureFrom(resp)
	}
	var listing struct {
		Properties struct {
			Quality string `json:"quality"`
		} `json:"properties"`
		Tables []struct {
			Name string `json:"name"`
		} `json:"tables"`
	}
	if err := json.Unmarshal(resp.Body, &listing); err != nil {
		return nil, ListNamespaceTablesOutput{}, toolFailure{text: "unexpected table listing response"}
	}
	objects := make([]LakeObject, 0, len(listing.Tables))
	for _, t := range listing.Tables {
		if validIdentifier(t.Name) {
			objects = append(objects, LakeObject{Name: t.Name, Kind: kindTable})
		}
	}
	views, err := namespaceViews(ctx, req, d, in)
	if err != nil {
		return nil, ListNamespaceTablesOutput{}, err
	}
	objects = append(objects, views...)
	sort.SliceStable(objects, func(i, j int) bool { return objects[i].Name < objects[j].Name })
	return nil, ListNamespaceTablesOutput{Catalog: in.Catalog, Namespace: in.Namespace, Quality: listing.Properties.Quality, Objects: objects}, nil
}

// namespaceViews returns the namespace's views; a disabled or forbidden views
// module (404/403) means none rather than an error.
func namespaceViews(ctx context.Context, req *mcp.CallToolRequest, d Deps, in namespaceArgs) ([]LakeObject, error) {
	viewsPath, _ := path("catalog/namespace", "views", "catalog", in.Catalog, in.Namespace)
	resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodGet, Path: viewsPath, Route: "/views/catalog/{catalog}/{namespace}"})
	if err != nil {
		return nil, err
	}
	if resp.Status == http.StatusNotFound || resp.Status == http.StatusForbidden {
		return nil, nil
	}
	if resp.Status >= 400 {
		return nil, failureFrom(resp)
	}
	var views []struct {
		Name string `json:"name"`
	}
	if err := json.Unmarshal(resp.Body, &views); err != nil {
		return nil, toolFailure{text: "unexpected views response"}
	}
	out := make([]LakeObject, 0, len(views))
	for _, v := range views {
		if validIdentifier(v.Name) {
			out = append(out, LakeObject{Name: v.Name, Kind: kindView})
		}
	}
	return out, nil
}
