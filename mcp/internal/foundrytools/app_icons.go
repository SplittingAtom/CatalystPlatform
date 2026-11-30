// Favicons for the Application Picker (CAT-250), fetched in-cluster.
//
// A Go port of the Foundry BFF's launcher (services/workspaces/app/routes/
// apps_launcher.py): the public app hosts sit behind forward-auth, so neither
// a browser nor this server could load an icon from there; the app's own
// Service (ws-<slug> in namespace <prefix><slug>, port 80) is reachable from
// the platform namespace. Best effort and cached: an icon-less or slow app
// costs its row a monogram, nothing more.
//
// The namespace is derived from the slug exactly as compute names it
// (core/compute/names.py workspace_namespace), never read from upstream:
// compute withholds namespace from a teammate's row (foundry_projection.py),
// and a derived name never leaves this file.
//
// Hardening over the BFF: the host is built only from a validated slug and
// the configured prefix, redirects may not leave that host, no proxy is used,
// only image types are inlined, a page-declared data: icon must itself be a
// well-formed base64 image, every body is read through a byte cap, and
// concurrent requests for one app share a single fetch.
package foundrytools

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"
)

const (
	iconTimeout   = 2 * time.Second
	iconMaxBytes  = 96 * 1024
	iconPageBytes = 200_000
	iconCacheTTL  = 10 * time.Minute
	// A miss expires sooner: an app that was still warming up gets another
	// chance in a minute, not ten.
	iconMissTTL   = time.Minute
	iconCacheMax  = 256
	iconRedirects = 3
)

var (
	dnsLabelPattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
	linkTagPattern  = regexp.MustCompile(`(?i)<link\b[^>]*>`)
	// Attribute values are matched by their own quote, so an inline SVG
	// (href="data:image/svg+xml,%3Csvg xmlns='...'") is not cut at the inner '.
	relPattern      = regexp.MustCompile(`(?i)\brel=(?:"([^"]*)"|'([^']*)')`)
	hrefPattern     = regexp.MustCompile(`(?i)\bhref=(?:"([^"]+)"|'([^']+)')`)
	dataIconPattern = regexp.MustCompile(`^data:(image/[a-z0-9.+-]+);base64,[A-Za-z0-9+/]+={0,2}$`)
)

// iconTypes are the media types inlined as data: URIs. SVG is safe here: the
// app renders icons with <img>, which never runs SVG script.
var iconTypes = map[string]bool{
	"image/png": true, "image/x-icon": true, "image/vnd.microsoft.icon": true, "image/svg+xml": true,
	"image/gif": true, "image/jpeg": true, "image/webp": true,
}

type iconEntry struct {
	expires time.Time
	icon    string // "" is a cached miss
}

// inflightIcon is one fetch other callers for the same app wait on.
type inflightIcon struct {
	done chan struct{}
	icon string
}

// IconFetcher fetches and caches application favicons. Safe for concurrent use.
type IconFetcher struct {
	client *http.Client
	// base builds an app's in-cluster origin from its validated slug; tests
	// point it at an httptest server.
	base func(slug string) string
	now  func() time.Time

	mu       sync.Mutex
	cache    map[string]iconEntry
	inflight map[string]*inflightIcon
}

// NewIconFetcher fetches from http://ws-<slug>.<nsPrefix><slug>.svc.cluster.local:80,
// the Service the Foundry provisioner creates for every Runtime. A slug whose
// derived namespace is not a DNS label is never fetched.
func NewIconFetcher(nsPrefix string) *IconFetcher {
	return newIconFetcher(func(slug string) string {
		ns := nsPrefix + slug
		if !dnsLabelPattern.MatchString(ns) {
			return ""
		}
		return fmt.Sprintf("http://ws-%s.%s.svc.cluster.local:80", slug, ns)
	})
}

func newIconFetcher(base func(slug string) string) *IconFetcher {
	return &IconFetcher{
		base: base, now: time.Now, cache: map[string]iconEntry{}, inflight: map[string]*inflightIcon{},
		client: &http.Client{
			Timeout:       iconTimeout,
			CheckRedirect: sameHostRedirects,
			// Cluster-local only: never through an HTTP(S)_PROXY.
			Transport: &http.Transport{Proxy: nil, MaxIdleConnsPerHost: 2, IdleConnTimeout: 30 * time.Second},
		},
	}
}

// sameHostRedirects follows at most iconRedirects redirects, none of which
// may leave the app's own host.
func sameHostRedirects(req *http.Request, via []*http.Request) error {
	if len(via) >= iconRedirects {
		return errors.New("too many redirects")
	}
	if req.URL.Host != via[0].URL.Host {
		return errors.New("redirect leaves the app's host")
	}
	return nil
}

// Icon returns runtime rt's favicon as a data: URI, or "" when it has none,
// is not ready, or its slug is unusable. Concurrent calls for one Runtime
// share a fetch; a fetch cut short by ctx is not cached.
func (f *IconFetcher) Icon(ctx context.Context, rt Runtime) string {
	if f == nil || rt.Status != "ready" || !slugPattern.MatchString(rt.Slug) {
		return ""
	}
	base := f.base(rt.Slug)
	if base == "" {
		return ""
	}
	f.mu.Lock()
	if e, ok := f.cache[rt.ID]; ok && f.now().Before(e.expires) {
		f.mu.Unlock()
		return e.icon
	}
	if w, ok := f.inflight[rt.ID]; ok {
		f.mu.Unlock()
		select {
		case <-w.done:
			return w.icon
		case <-ctx.Done():
			return ""
		}
	}
	w := &inflightIcon{done: make(chan struct{})}
	f.inflight[rt.ID] = w
	f.mu.Unlock()

	w.icon = f.fetch(ctx, base)
	f.mu.Lock()
	delete(f.inflight, rt.ID)
	if ctx.Err() == nil {
		f.storeLocked(rt.ID, w.icon)
	}
	f.mu.Unlock()
	close(w.done)
	return w.icon
}

// storeLocked caches one result. Callers hold mu.
func (f *IconFetcher) storeLocked(id, icon string) {
	if _, exists := f.cache[id]; !exists && len(f.cache) >= iconCacheMax {
		var oldest string
		var at time.Time
		for k, e := range f.cache {
			if oldest == "" || e.expires.Before(at) {
				oldest, at = k, e.expires
			}
		}
		delete(f.cache, oldest)
	}
	ttl := iconMissTTL
	if icon != "" {
		ttl = iconCacheTTL
	}
	f.cache[id] = iconEntry{expires: f.now().Add(ttl), icon: icon}
}

// fetch tries /favicon.ico, then the <link rel=icon> the root page declares.
func (f *IconFetcher) fetch(ctx context.Context, base string) string {
	if body, kind, ok := f.get(ctx, base+"/favicon.ico", iconMaxBytes); ok {
		if icon := asDataURI(body, kind); icon != "" {
			return icon
		}
	}
	page, _, ok := f.get(ctx, base+"/", iconPageBytes)
	if !ok {
		return ""
	}
	href := declaredIcon(string(page))
	switch {
	case href == "":
		return ""
	case strings.HasPrefix(href, "data:"):
		return inlineDataIcon(href)
	case strings.Contains(href, "://"):
		return "" // an absolute URL elsewhere: never fetched
	}
	body, kind, ok := f.get(ctx, base+"/"+strings.TrimLeft(href, "/"), iconMaxBytes)
	if !ok {
		return ""
	}
	return asDataURI(body, kind)
}

// inlineDataIcon accepts a page-declared data: icon: a well-formed base64
// image as is, or a URL-encoded SVG (data:image/svg+xml,<percent-encoded>),
// decoded and re-encoded as base64. Anything else is "".
func inlineDataIcon(href string) string {
	if len(href) > 3*iconMaxBytes+64 {
		return ""
	}
	if m := dataIconPattern.FindStringSubmatch(href); m != nil {
		if len(href) <= base64.StdEncoding.EncodedLen(iconMaxBytes)+64 && iconTypes[strings.ToLower(m[1])] {
			return href
		}
		return ""
	}
	header, payload, ok := strings.Cut(href, ",")
	if !ok || !strings.EqualFold(strings.TrimSuffix(strings.TrimSuffix(header, ";utf8"), ";charset=utf-8"), "data:image/svg+xml") {
		return ""
	}
	svg, err := url.PathUnescape(payload)
	if err != nil {
		return ""
	}
	return asDataURI([]byte(svg), "image/svg+xml")
}

// declaredIcon is the href of the first <link> whose rel has the exact token
// "icon" ("icon", "shortcut icon"); apple-touch-icon and mask-icon are other
// tokens (often a monochrome or oversized image) and are skipped.
func declaredIcon(page string) string {
	for _, tag := range linkTagPattern.FindAllString(page, 64) {
		rel := relPattern.FindStringSubmatch(tag)
		if rel == nil || !hasToken(rel[1]+rel[2], "icon") {
			continue
		}
		if href := hrefPattern.FindStringSubmatch(tag); href != nil {
			return strings.TrimSpace(href[1] + href[2])
		}
	}
	return ""
}

func hasToken(list, token string) bool {
	for _, t := range strings.Fields(list) {
		if strings.EqualFold(t, token) {
			return true
		}
	}
	return false
}

// get is one GET with the byte cap applied; ok only for a 200 that fit.
func (f *IconFetcher) get(ctx context.Context, url string, limit int) ([]byte, string, bool) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, "", false
	}
	resp, err := f.client.Do(req)
	if err != nil {
		return nil, "", false
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, "", false
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, int64(limit)+1))
	if err != nil || len(body) > limit {
		return nil, "", false
	}
	return body, resp.Header.Get("Content-Type"), true
}

// asDataURI inlines an icon body of an allowed image type within the cap.
func asDataURI(body []byte, contentType string) string {
	kind := strings.ToLower(strings.TrimSpace(strings.SplitN(contentType, ";", 2)[0]))
	if len(body) == 0 || len(body) > iconMaxBytes || !iconTypes[kind] {
		return ""
	}
	return "data:" + kind + ";base64," + base64.StdEncoding.EncodeToString(body)
}
