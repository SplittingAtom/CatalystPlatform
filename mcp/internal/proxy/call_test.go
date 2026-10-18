package proxy

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func toolRequest(header http.Header) *mcp.CallToolRequest {
	return &mcp.CallToolRequest{Extra: &mcp.RequestExtra{Header: header}}
}

func TestCallForwardsCredentialFromToolRequest(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != secretKey {
			w.WriteHeader(http.StatusUnauthorized)
			_, _ = io.WriteString(w, `{"detail":"Not authenticated"}`)
			return
		}
		w.WriteHeader(http.StatusForbidden)
		_, _ = io.WriteString(w, `{"detail":"Permission denied"}`)
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)

	res, err := c.Call(context.Background(), toolRequest(http.Header{"Authorization": {"Bearer " + secretKey}}),
		Request{Method: http.MethodGet, Path: "/x", Route: "/x"})
	if err != nil {
		t.Fatalf("Call: %v", err)
	}
	if !res.IsError || structured(t, res) != `{"status_code":403,"detail":"Permission denied"}` {
		t.Fatalf("result = %+v %s", res, structured(t, res))
	}
}

func TestCallWithoutExtraSendsNoCredential(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != "" || r.Header.Get("Authorization") != "" {
			t.Errorf("unexpected credential")
		}
		_, _ = io.WriteString(w, `{}`)
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	if _, err := c.Call(context.Background(), &mcp.CallToolRequest{}, Request{Method: http.MethodGet, Path: "/x"}); err != nil {
		t.Fatalf("Call: %v", err)
	}
}

func TestCallRejectsTwoCredentialsWithoutCallingUpstream(t *testing.T) {
	called := false
	api := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { called = true }))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	_, err := c.Call(context.Background(), toolRequest(http.Header{
		"X-Api-Key": {secretKey}, "Authorization": {"Bearer other"},
	}), Request{Method: http.MethodGet, Path: "/x"})
	var wire *jsonrpc.Error
	if !errors.As(err, &wire) || wire.Code != jsonrpc.CodeInvalidRequest {
		t.Fatalf("err = %v, want invalid request", err)
	}
	if called {
		t.Fatalf("upstream called despite two credentials")
	}
}

func TestCallMapsProxyErrorsToWireErrors(t *testing.T) {
	api := httptest.NewServer(http.NotFoundHandler())
	base := api.URL
	api.Close()
	c, _ := newClient(t, base, time.Second, 1<<20)
	_, err := c.Call(context.Background(), &mcp.CallToolRequest{}, Request{Method: http.MethodGet, Path: "/x"})
	var wire *jsonrpc.Error
	if !errors.As(err, &wire) || wire.Code != CodeUpstreamUnavailable {
		t.Fatalf("err = %v, want code %d", err, CodeUpstreamUnavailable)
	}
}
