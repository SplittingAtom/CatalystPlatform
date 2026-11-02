package proxy

import (
	"fmt"
	"math"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

// Proxy-level JSON-RPC error codes, inside the implementation-defined range
// -32000..-32019 of the 2026-07-28 allocation policy and clear of the SDK's
// own -32001/-32002 (owner decision 2026-10-18, CAT-219).
const (
	CodeUpstreamTimeout     int64 = -32010
	CodeUpstreamUnavailable int64 = -32011
	CodeResponseTooLarge    int64 = -32012
	// CodeTooManyQueries: the principal's query slots stayed full for the
	// whole wait (spec M16; owner decision 2026-10-18, CAT-225).
	CodeTooManyQueries int64 = -32013
	// CodeRateLimited: the principal spent its per-minute budget of a
	// tool-level rate limit (foundry-mcp mutations, F4). The HTTP-level
	// limit stays a 429; a tool call has no status of its own.
	CodeRateLimited int64 = -32014
)

// Names carried in the error message and data.
const (
	NameUpstreamTimeout     = "upstream_timeout"
	NameUpstreamUnavailable = "upstream_unavailable"
	NameResponseTooLarge    = "response_too_large"
	NameTooManyQueries      = "too_many_concurrent_queries"
	NameTooManyMutations    = "too_many_concurrent_mutations"
	NameRateLimited         = "rate_limited"
)

// TooManyQueries is the wire error for exhausted query slots.
func TooManyQueries() error {
	return newError(CodeTooManyQueries, NameTooManyQueries, "this principal already has the maximum number of queries running; retry shortly").Wire()
}

// TooManyMutations is the wire error for exhausted mutation slots: the
// query-slot code and shape, with its own name.
func TooManyMutations() error {
	return newError(CodeTooManyQueries, NameTooManyMutations, "this principal already has the maximum number of mutations running; retry shortly").Wire()
}

// RateLimited is the wire error for a spent per-minute budget. The data
// carries the whole seconds to wait, like the HTTP limit's Retry-After.
func RateLimited(retry time.Duration) error {
	secs := max(int(math.Ceil(retry.Seconds())), 1)
	e := newError(CodeRateLimited, NameRateLimited, fmt.Sprintf("too many mutations for this principal; retry in %ds", secs))
	data := fmt.Sprintf(`{"error":%q,"retry_after_seconds":%d}`, e.Name, secs)
	return &jsonrpc.Error{Code: e.Code, Message: e.Error(), Data: []byte(data)}
}

// Error is a failure of the proxy itself, as opposed to an API error status,
// which becomes an isError tool result instead.
type Error struct {
	Code   int64
	Name   string
	Detail string
}

func newError(code int64, name, detail string) *Error {
	return &Error{Code: code, Name: name, Detail: detail}
}

func (e *Error) Error() string { return e.Name + ": " + e.Detail }

// Wire converts the error to the JSON-RPC error a tool handler returns.
func (e *Error) Wire() error {
	data := []byte(`{"error":"` + e.Name + `"}`)
	return &jsonrpc.Error{Code: e.Code, Message: e.Error(), Data: data}
}
