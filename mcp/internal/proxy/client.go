// Package proxy makes the one upstream REST call behind every tool (spec M2):
// one request, the caller's normalized credential, a timeout, a response cap,
// no retries and no redirects.
package proxy

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
)

const (
	defaultDialTimeout  = 5 * time.Second
	tlsHandshakeTimeout = 5 * time.Second
	idleConnTimeout     = 90 * time.Second
	maxIdleConnsPerHost = 32
)

var errRedirect = errors.New("upstream redirected")

// Options configures a Client.
type Options struct {
	BaseURL          string // no trailing slash
	Timeout          time.Duration
	MaxResponseBytes int64
	Logger           *slog.Logger
	UserAgent        string
	// DialTimeout bounds connection setup; zero means 5 s.
	DialTimeout time.Duration
	// DisableKeepAlives opens a fresh connection per request. A ClusterIP
	// Service balances per TCP connection, so pooled keep-alive connections
	// pin traffic to whichever replicas they first reached; with this set each
	// request is balanced (CAT-258). Costs one in-cluster TCP handshake.
	DisableKeepAlives bool
}

// Client is safe for concurrent use and holds no per-caller state.
type Client struct {
	base      string
	http      *http.Client
	maxBytes  int64
	logger    *slog.Logger
	userAgent string
}

// Request is one upstream call. Path must come from Path or be a fixed route.
type Request struct {
	Method string
	Path   string
	// Route is the path template ("/tables/{namespace}/{table}/schema") used
	// in logs and metrics; Path carries tool arguments and is never logged.
	Route string
	Query url.Values
	JSON  any // marshalled as the request body when non-nil

	origin http.Header // set by Call and CallRaw, see originOf
}

// Response is the upstream status and raw body.
type Response struct {
	Status int
	Body   []byte
}

// New builds a Client with its own transport.
func New(opts Options) *Client {
	dial := opts.DialTimeout
	if dial == 0 {
		dial = defaultDialTimeout
	}
	transport := &http.Transport{
		Proxy:                 nil,
		DialContext:           (&net.Dialer{Timeout: dial}).DialContext,
		TLSHandshakeTimeout:   tlsHandshakeTimeout,
		ResponseHeaderTimeout: opts.Timeout,
		IdleConnTimeout:       idleConnTimeout,
		MaxIdleConnsPerHost:   maxIdleConnsPerHost,
		DisableKeepAlives:     opts.DisableKeepAlives,
	}
	return &Client{
		base: opts.BaseURL,
		http: &http.Client{
			Transport:     transport,
			Timeout:       opts.Timeout,
			CheckRedirect: func(*http.Request, []*http.Request) error { return errRedirect },
		},
		maxBytes:  opts.MaxResponseBytes,
		logger:    opts.Logger,
		userAgent: opts.UserAgent,
	}
}

// ErrBadSegment is returned by Path for a segment that could change the
// upstream route once the API percent-decodes the path.
var ErrBadSegment = errors.New("invalid path segment")

// Path joins escaped segments into an absolute path. A segment that is empty,
// a dot segment, or contains '/', '\\', '%', '?', '#' or a control character is
// refused: uvicorn decodes the path before routing, so escaping alone would
// not stop "a/../b" from reaching another route.
func Path(segments ...string) (string, error) {
	var b strings.Builder
	for _, s := range segments {
		if !safeSegment(s) {
			return "", ErrBadSegment
		}
		b.WriteByte('/')
		b.WriteString(url.PathEscape(s))
	}
	return b.String(), nil
}

func safeSegment(s string) bool {
	if s == "" || s == "." || s == ".." {
		return false
	}
	return !strings.ContainsFunc(s, func(r rune) bool {
		return r < 0x20 || r == 0x7f || strings.ContainsRune(`/\%?#`, r)
	})
}

// Do performs req with cred (the zero Credential sends none). An API error
// status is a normal Response; only proxy failures return an error, and
// those are *Error unless the caller's context was cancelled.
func (c *Client) Do(ctx context.Context, cred auth.Credential, req Request) (Response, error) {
	httpReq, err := c.build(ctx, cred, req)
	if err != nil {
		return Response{}, err
	}
	start := time.Now()
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return Response{}, c.classify(ctx, req, err)
	}
	observe.RecordUpstream(ctx, resp.StatusCode, time.Since(start))
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, c.maxBytes+1))
	if err != nil {
		return Response{}, c.classify(ctx, req, err)
	}
	if resp.StatusCode >= 300 && resp.StatusCode < 400 {
		c.logger.Warn("upstream redirect refused", "method", req.Method, "route", req.routeLabel(), "status", resp.StatusCode)
		return Response{}, newError(CodeUpstreamUnavailable, NameUpstreamUnavailable, "upstream answered with a redirect")
	}
	if int64(len(body)) > c.maxBytes {
		c.logger.Warn("upstream response too large", "method", req.Method, "route", req.routeLabel(), "limit_bytes", c.maxBytes)
		return Response{}, newError(CodeResponseTooLarge, NameResponseTooLarge,
			fmt.Sprintf("upstream response exceeds %d bytes", c.maxBytes))
	}
	c.logger.Debug("upstream", "method", req.Method, "route", req.routeLabel(), "status", resp.StatusCode,
		"duration_ms", time.Since(start).Milliseconds())
	return Response{Status: resp.StatusCode, Body: body}, nil
}

func (c *Client) build(ctx context.Context, cred auth.Credential, req Request) (*http.Request, error) {
	if !validPath(req.Path) {
		return nil, errors.New("proxy: invalid upstream path for route " + req.routeLabel())
	}
	target := c.base + req.Path
	if len(req.Query) > 0 {
		target += "?" + req.Query.Encode()
	}
	var body io.Reader
	if req.JSON != nil {
		raw, err := encodeJSON(req.JSON)
		if err != nil {
			return nil, fmt.Errorf("proxy: encode body: %w", err)
		}
		body = bytes.NewReader(raw)
	}
	httpReq, err := http.NewRequestWithContext(ctx, req.Method, target, body)
	if err != nil {
		return nil, errors.New("proxy: cannot build upstream request for route " + req.routeLabel())
	}
	httpReq.Header.Set("Accept", "application/json")
	httpReq.Header.Set("User-Agent", c.userAgent)
	if body != nil {
		httpReq.Header.Set("Content-Type", "application/json")
	}
	for name, values := range req.origin {
		httpReq.Header[name] = values
	}
	cred.Apply(httpReq.Header)
	observe.InjectTrace(ctx, httpReq.Header) // W3C trace context continues upstream (spec M15)
	return httpReq, nil
}

// encodeJSON marshals without HTML escaping, so SQL such as "ts > now()"
// reaches the API as written rather than as \u003e.
func encodeJSON(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(buf.Bytes(), []byte("\n")), nil
}

func (r Request) routeLabel() string {
	if r.Route == "" {
		return "unlabelled"
	}
	return r.Route
}

// validPath accepts exactly what Path can produce: an absolute path whose
// every segment is a safe segment in canonical escaped form.
func validPath(p string) bool {
	if !strings.HasPrefix(p, "/") {
		return false
	}
	for _, seg := range strings.Split(p[1:], "/") {
		raw, err := url.PathUnescape(seg)
		if err != nil || !safeSegment(raw) || url.PathEscape(raw) != seg {
			return false
		}
	}
	return true
}

func (c *Client) classify(ctx context.Context, req Request, err error) error {
	if ctx.Err() != nil && !errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return ctx.Err() // the caller went away; nothing to report upstream
	}
	var netErr net.Error
	var opErr *net.OpError
	switch {
	case errors.As(err, &opErr) && opErr.Op == "dial":
		c.logger.Warn("upstream unavailable", "method", req.Method, "route", req.routeLabel(), "error_type", "dial")
		return newError(CodeUpstreamUnavailable, NameUpstreamUnavailable, "upstream unreachable")
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &netErr) && netErr.Timeout():
		c.logger.Warn("upstream timeout", "method", req.Method, "route", req.routeLabel())
		return newError(CodeUpstreamTimeout, NameUpstreamTimeout, "upstream did not answer in time")
	case errors.Is(err, errRedirect):
		c.logger.Warn("upstream redirect refused", "method", req.Method, "route", req.routeLabel())
		return newError(CodeUpstreamUnavailable, NameUpstreamUnavailable, "upstream answered with a redirect")
	default:
		c.logger.Warn("upstream unavailable", "method", req.Method, "route", req.routeLabel(), "error_type", fmt.Sprintf("%T", err))
		return newError(CodeUpstreamUnavailable, NameUpstreamUnavailable, "upstream unreachable")
	}
}
