package foundrytools

import (
	"context"
	"encoding/base64"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const (
	appReady   = "5a1b2c3d-0000-4000-8000-0000000000a1" // acme/site "sales-dash", ready
	appStopped = "5a1b2c3d-0000-4000-8000-0000000000a2" // acme/site "batch", stopped
	appML      = "5a1b2c3d-0000-4000-8000-0000000000a3" // ml-lab "api", ready
	pngBytes   = "\x89PNG\r\n\x1a\nfake"
)

// appRow is a teammate's application as compute's /foundry list sends it to
// a non-owner: the reduced row (foundry_projection.REDUCED_ROW_KEYS), so no
// namespace. Icons must still be found (the namespace is derived from slug).
func appRow(id, name, status, slug, sub, ws string) map[string]any {
	full := listRow(id, name, "application", status, ws+"/site")
	full["slug"], full["subdomain"] = slug, sub
	reduced := map[string]any{"mine": false}
	for _, k := range []string{"id", "slug", "name", "type", "status", "status_message", "project_ref", "workspace_ref",
		"container_id", "container", "package", "cpus", "memory_mb", "storage_gb", "access_tier", "subdomain",
		"created_at", "paused_at", "owner_name"} {
		if v, ok := full[k]; ok {
			reduced[k] = v
		}
	}
	return reduced
}

// pickerFake: two workspaces; acme has two applications plus a development
// Runtime and an agent (both must be left out), ml-lab one application.
func pickerFake(t *testing.T) *fakeCompute {
	t.Helper()
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces", map[string]any{
		"workspaces": []any{map[string]any{"ref": "acme"}, map[string]any{"ref": "ml-lab"}}, "identity": "member",
	})
	f.replyJSON(t, "/foundry/workspaces/acme/runtimes", []any{
		appRow(appStopped, "acme-site--batch", "stopped", "acme-batch-1", "acme-batch", "acme"),
		listRow(idA, "acme-site--dev", "development", "ready", "acme/site"),
		listRow(idE, "agent--acme--x", "agent", "ready", "acme/site"),
		appRow(appReady, "acme-site--sales-dash", "ready", "acme-sales-1", "acme-sales", "acme"),
	})
	f.replyJSON(t, "/foundry/workspaces/ml-lab/runtimes", []any{
		appRow(appML, "ml-lab-site--api", "ready", "ml-api-1", "ml-api", "ml-lab"),
	})
	return f
}

type pickerOut struct {
	Raw    []map[string]any `json:"apps"`
	Count  int              `json:"count"`
	Errors []map[string]any `json:"errors"`
}

func openPicker(t *testing.T, f *fakeCompute, d Deps) (pickerOut, string) {
	t.Helper()
	res, err := call(t, sessionWith(t, f, d), "open_application_picker", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("open_application_picker: %v %s", err, resultText(res))
	}
	var out pickerOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

// CAT-250 ac-1: every application across the caller's workspaces, ready
// first then by name, with the launcher's display name and the app URL;
// development and agent Runtimes never appear; no icon, no namespace.
func TestOpenApplicationPickerListsApplicationsAcrossWorkspaces(t *testing.T) {
	f := pickerFake(t)
	out, text := openPicker(t, f, Deps{AppsBaseDomain: "app.foundry.example.io"})
	var got []string
	for _, a := range out.Raw {
		got = append(got, a["runtime_id"].(string)+"="+a["name"].(string)+"@"+a["status"].(string))
	}
	want := []string{appML + "=api@ready", appReady + "=sales dash@ready", appStopped + "=batch@stopped"}
	if strings.Join(got, ",") != strings.Join(want, ",") || out.Count != 3 {
		t.Fatalf("apps = %v, want %v", got, want)
	}
	if out.Raw[1]["url"] != "https://acme-sales.app.foundry.example.io" || out.Raw[1]["workspace_ref"] != "acme" {
		t.Errorf("row = %v", out.Raw[1])
	}
	for _, leak := range []string{"namespace", "catalyst-ws-", "\"icon\"", "data:image", "sk_live_leak"} {
		if strings.Contains(text, leak) {
			t.Errorf("output carries %q: %s", leak, text)
		}
	}
	if !strings.Contains(text, "3 application(s), 2 ready") {
		t.Errorf("summary = %s", text)
	}
	for _, c := range f.requests() { // membership-scoped routes only, never ?all=true
		if strings.Contains(c.Query, "all=") || c.Path == "/runtimes" {
			t.Errorf("unscoped listing: %+v", c)
		}
	}
}

// A workspace that fails to list is reported; the others still are.
func TestOpenApplicationPickerReportsAFailedWorkspace(t *testing.T) {
	f := pickerFake(t)
	f.reply("/foundry/workspaces/ml-lab/runtimes", http.StatusForbidden, `{"detail":"not a member"}`)
	out, text := openPicker(t, f, Deps{AppsBaseDomain: "app.foundry.example.io"})
	if out.Count != 2 || len(out.Errors) != 1 || out.Errors[0]["workspace_ref"] != "ml-lab" {
		t.Fatalf("out = %+v", out)
	}
	if !strings.Contains(text, "1 workspace(s) could not be listed") {
		t.Errorf("summary = %s", text)
	}
}

// appServer serves each app's in-cluster origin under /<slug>.
type appServer struct {
	srv  *httptest.Server
	hits atomic.Int64
}

func newAppServer(t *testing.T, routes map[string]http.HandlerFunc) *appServer {
	t.Helper()
	a := &appServer{}
	a.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		a.hits.Add(1)
		if h, ok := routes[r.URL.Path]; ok {
			h(w, r)
			return
		}
		http.NotFound(w, r)
	}))
	t.Cleanup(a.srv.Close)
	return a
}

func (a *appServer) fetcher() *IconFetcher {
	return newIconFetcher(func(slug string) string { return a.srv.URL + "/" + slug })
}

func image(kind, body string) http.HandlerFunc {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", kind)
		_, _ = io.WriteString(w, body)
	}
}

func html(body string) http.HandlerFunc { return image("text/html; charset=utf-8", body) }

// CAT-250 ac-2: get_app_icons inlines ready apps' favicons (favicon.ico, then
// the page's <link rel=icon>), skips non-ready apps, and keeps namespace out.
func TestGetAppIconsFetchesFaviconsInCluster(t *testing.T) {
	f := pickerFake(t)
	apps := newAppServer(t, map[string]http.HandlerFunc{
		"/acme-sales-1/favicon.ico": image("image/png", pngBytes),
		"/ml-api-1/":                html(`<html><head><LINK rel="shortcut icon" href="/static/logo.svg"></head></html>`),
		"/ml-api-1/static/logo.svg": image("image/svg+xml", "<svg/>"),
		"/acme-batch-1/favicon.ico": image("image/png", pngBytes), // stopped: must not be fetched
	})
	res, err := call(t, sessionWith(t, f, Deps{Icons: apps.fetcher()}), "get_app_icons", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("get_app_icons: %v %s", err, resultText(res))
	}
	var out struct {
		Icons []map[string]string `json:"icons"`
		Count int                 `json:"count"`
	}
	structuredOf(t, res, &out)
	got := map[string]string{}
	for _, i := range out.Icons {
		got[i["runtime_id"]] = i["icon"]
	}
	wantPNG := "data:image/png;base64," + base64.StdEncoding.EncodeToString([]byte(pngBytes))
	wantSVG := "data:image/svg+xml;base64," + base64.StdEncoding.EncodeToString([]byte("<svg/>"))
	if out.Count != 2 || got[appReady] != wantPNG || got[appML] != wantSVG {
		t.Fatalf("icons = %v", got)
	}
	if _, ok := got[appStopped]; ok {
		t.Error("a stopped app's icon was fetched")
	}
	if strings.Contains(resultText(res), "data:") {
		t.Error("the text block carries icon data")
	}
}

func TestGetAppIconsWithoutAFetcherReturnsNone(t *testing.T) {
	res, err := call(t, session(t, pickerFake(t)), "get_app_icons", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("get_app_icons: %v %s", err, resultText(res))
	}
	var out struct {
		Count int `json:"count"`
	}
	structuredOf(t, res, &out)
	if out.Count != 0 {
		t.Fatalf("count = %d", out.Count)
	}
}

// Hardening: only image types inline, within the byte cap; a page-declared
// icon elsewhere or a non-image data: URI is ignored; redirects may not
// leave the app's host; an unusable slug or namespace is never fetched.
func TestIconFetcherRefusesUnsafeOrOversizeIcons(t *testing.T) {
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "image/png")
		_, _ = io.WriteString(w, pngBytes)
	}))
	t.Cleanup(other.Close)
	big := strings.Repeat("x", iconMaxBytes+1)
	apps := newAppServer(t, map[string]http.HandlerFunc{
		"/html-favicon/favicon.ico": html("<html>not an icon</html>"),
		"/oversize/favicon.ico":     image("image/png", big),
		"/abs-href/":                html(`<link rel="icon" href="https://evil.example/x.png">`),
		"/data-html/":               html(`<link rel="icon" href="data:text/html;base64,PHNjcmlwdD4=">`),
		"/data-png/":                html(`<link rel="icon" href="data:image/png;base64,iVBORw0KGgo=">`),
		// An inline URL-encoded SVG with single quotes inside a double-quoted
		// href (the AutoML Studio page does this; the portal BFF truncates it).
		"/data-svg/": html(`<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'%3E%3C/svg%3E">`),
		"/data-txt/": html(`<link rel="icon" href="data:text/html,%3Cscript%3E">`),
		// apple-touch-icon / mask-icon come first and must be skipped for rel="shortcut icon".
		"/rel-tokens/": html(`<link rel="apple-touch-icon" href="/touch.png"><link rel="mask-icon" href="/mask.svg">` +
			`<link href="/real.png" rel="shortcut icon">`),
		"/rel-tokens/real.png":  image("image/png", pngBytes),
		"/rel-tokens/touch.png": image("image/png", "touch"),
		"/rel-tokens/mask.svg":  image("image/svg+xml", "<svg/>"),
		"/redirect-out/favicon.ico": func(w http.ResponseWriter, r *http.Request) {
			http.Redirect(w, r, other.URL+"/x.png", http.StatusFound)
		},
	})
	ctx := context.Background()
	f := apps.fetcher()
	for slug, want := range map[string]string{
		"html-favicon": "", "oversize": "", "abs-href": "", "data-html": "", "redirect-out": "",
		"data-png":   "data:image/png;base64,iVBORw0KGgo=",
		"rel-tokens": "data:image/png;base64," + base64.StdEncoding.EncodeToString([]byte(pngBytes)),
		"data-svg":   "data:image/svg+xml;base64," + base64.StdEncoding.EncodeToString([]byte("<svg xmlns='http://www.w3.org/2000/svg'></svg>")),
		"data-txt":   "",
	} {
		if got := f.Icon(ctx, Runtime{ID: slug + "-id", Status: "ready", Slug: slug}); got != want {
			t.Errorf("%s: icon = %.60q, want %q", slug, got, want)
		}
	}
	before := apps.hits.Load()
	for _, rt := range []Runtime{{ID: appReady, Status: "ready", Slug: "Bad_Slug"},
		{ID: appReady, Status: "ready", Slug: "evil.example.com"}, {ID: appReady, Status: "stopped", Slug: "ok-slug"}} {
		if got := f.Icon(ctx, rt); got != "" {
			t.Errorf("%+v fetched %q", rt, got)
		}
	}
	if apps.hits.Load() != before {
		t.Error("an unusable Runtime caused a request")
	}
}

// The production origin is ws-<slug>.<prefix><slug>.svc, derived, never read;
// a slug whose derived namespace is not a DNS label gets no origin at all.
func TestIconFetcherDerivesTheInClusterOrigin(t *testing.T) {
	f := NewIconFetcher("catalyst-ws-")
	if got, want := f.base("acme-sales-1"), "http://ws-acme-sales-1.catalyst-ws-acme-sales-1.svc.cluster.local:80"; got != want {
		t.Fatalf("base = %q, want %q", got, want)
	}
	if got := f.base(strings.Repeat("a", 60)); got != "" { // catalyst-ws- + 60 > 63
		t.Fatalf("over-long namespace accepted: %q", got)
	}
}

// Concurrent callers for one app share a single fetch (race-checked).
func TestIconFetcherSharesConcurrentFetches(t *testing.T) {
	release := make(chan struct{})
	apps := newAppServer(t, map[string]http.HandlerFunc{"/slow/favicon.ico": func(w http.ResponseWriter, r *http.Request) {
		<-release
		image("image/png", pngBytes)(w, r)
	}})
	f := apps.fetcher()
	rt := Runtime{ID: appReady, Status: "ready", Slug: "slow"}
	results := make(chan string, 8)
	for range 8 {
		go func() { results <- f.Icon(context.Background(), rt) }()
	}
	time.Sleep(50 * time.Millisecond)
	close(release)
	for range 8 {
		if <-results == "" {
			t.Fatal("a waiter got no icon")
		}
	}
	if n := apps.hits.Load(); n != 1 {
		t.Fatalf("requests = %d, want 1", n)
	}
}

// Icons beyond iconsMaxTotalBytes are left out and the answer says so.
func TestAppIconsCapsTheTotalSize(t *testing.T) {
	big := strings.Repeat("x", iconMaxBytes) // ~128 KiB as base64
	routes := map[string]http.HandlerFunc{}
	var runtimes []Runtime
	for i := range 20 {
		slug := fmt.Sprintf("app-%02d", i)
		routes["/"+slug+"/favicon.ico"] = image("image/png", big)
		runtimes = append(runtimes, Runtime{ID: fmt.Sprintf("5a1b2c3d-0000-4000-8000-0000000001%02d", i), Status: "ready", Slug: slug})
	}
	out := appIcons(context.Background(), newAppServer(t, routes).fetcher(), runtimes)
	total := 0
	for _, i := range out.Icons {
		total += len(i.Icon)
	}
	if !out.Truncated || out.Count == 0 || out.Count == 20 || total > iconsMaxTotalBytes {
		t.Fatalf("count=%d total=%d truncated=%v", out.Count, total, out.Truncated)
	}
}

// Hits are cached for iconCacheTTL and misses for iconMissTTL.
func TestIconFetcherCachesHitsAndMisses(t *testing.T) {
	apps := newAppServer(t, map[string]http.HandlerFunc{"/hit/favicon.ico": image("image/png", pngBytes)})
	f := apps.fetcher()
	now := time.Unix(1_700_000_000, 0)
	f.now = func() time.Time { return now }
	ctx := context.Background()
	hit := Runtime{ID: appReady, Status: "ready", Slug: "hit"}
	miss := Runtime{ID: appML, Status: "ready", Slug: "miss"}

	first := f.Icon(ctx, hit)
	f.Icon(ctx, miss)
	n := apps.hits.Load()
	if first == "" || f.Icon(ctx, hit) != first || f.Icon(ctx, miss) != "" || apps.hits.Load() != n {
		t.Fatal("a cached icon or miss was fetched again")
	}
	now = now.Add(iconMissTTL + time.Second)
	f.Icon(ctx, miss)
	f.Icon(ctx, hit)
	if got := apps.hits.Load() - n; got != 2 { // the miss retries (favicon + page); the hit is still cached
		t.Fatalf("requests after the miss TTL = %d, want 2", got)
	}
}
