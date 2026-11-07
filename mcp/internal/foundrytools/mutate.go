package foundrytools

import (
	"bytes"
	"context"
	"errors"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// mutation is the annotation set of a mutating tool: not read-only, not
// idempotent, closed world; destructive for stop and hibernate.
func mutation(destructive bool) *mcp.ToolAnnotations {
	openWorld := false
	return &mcp.ToolAnnotations{ReadOnlyHint: false, DestructiveHint: &destructive, IdempotentHint: false, OpenWorldHint: &openWorld}
}

// principalOf is the sub the introspection gate stamped on the request.
func principalOf(req *mcp.CallToolRequest) string {
	if req == nil || req.Extra == nil || req.Extra.Header == nil {
		return ""
	}
	return req.Extra.Header.Get(introspect.PrincipalHeader)
}

// admitMutation takes one of the caller's mutation slots, then spends one
// call of their per-minute budget, so only a call that will go upstream is
// counted. Overflow is the query-slot error (-32013), a spent budget the
// rate-limit error (-32014). The returned release is safe to defer.
func admitMutation(ctx context.Context, req *mcp.CallToolRequest, d Deps) (func(), error) {
	noop := func() {}
	if d.MutationSlots == nil && d.MutationRate == nil {
		return noop, nil
	}
	sub := principalOf(req)
	if sub == "" {
		// Unreachable behind the gate; fail closed rather than share a bucket.
		return nil, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: "unauthenticated"}
	}
	release := noop
	if d.MutationSlots != nil {
		r, err := d.MutationSlots.Acquire(ctx, sub)
		if errors.Is(err, limits.ErrTooManyQueries) {
			return nil, proxy.TooManyMutations()
		}
		if err != nil {
			return nil, err
		}
		release = r
	}
	if d.MutationRate != nil {
		if ok, retry := d.MutationRate.Allow(sub); !ok {
			release()
			return nil, proxy.RateLimited(retry)
		}
	}
	return release, nil
}

// postRuntime sends one mutating POST with the caller's credential (D-12:
// compute decides) under the mutation guardrails, and projects the Runtime
// compute answers with. Statuses >= 400 come back as the usual scrubbed
// failure; a body that is not a Runtime is unexpected.
func postRuntime(ctx context.Context, req *mcp.CallToolRequest, d Deps, path, route string, body any) (Runtime, error) {
	release, err := admitMutation(ctx, req, d)
	if err != nil {
		return Runtime{}, err
	}
	defer release()
	resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodPost, Path: path, Route: route, JSON: body})
	if err != nil {
		return Runtime{}, err
	}
	if resp.Status >= 400 {
		return Runtime{}, failureFrom(resp)
	}
	obj, err := decodeObject(resp.Body, route)
	if err != nil {
		return Runtime{}, err
	}
	rt, ok := projectRuntime(obj)
	if !ok {
		return Runtime{}, unexpected(route)
	}
	return rt, nil
}

// postJSON sends one mutating POST; see callRuntime.
func postJSON(ctx context.Context, req *mcp.CallToolRequest, d Deps, path, route string, body any) (map[string]any, error) {
	return callRuntime(ctx, req, d, http.MethodPost, path, route, body)
}

// callRuntime sends one mutating request (any method) with the caller's
// credential (D-12: compute decides) under the mutation guardrails and
// returns the JSON object compute answers with; an empty success body (a
// 204) is an empty object. Statuses >= 400 come back as the usual scrubbed
// failure; a non-empty body that is not an object is unexpected.
func callRuntime(ctx context.Context, req *mcp.CallToolRequest, d Deps, method, path, route string, body any) (map[string]any, error) {
	release, err := admitMutation(ctx, req, d)
	if err != nil {
		return nil, err
	}
	defer release()
	resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: method, Path: path, Route: route, JSON: body})
	if err != nil {
		return nil, err
	}
	if resp.Status >= 400 {
		return nil, failureFrom(resp)
	}
	if len(bytes.TrimSpace(resp.Body)) == 0 {
		return map[string]any{}, nil
	}
	return decodeObject(resp.Body, route)
}
