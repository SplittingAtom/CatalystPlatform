package proxy

import (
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
)

// Names carried in the error message and data.
const (
	NameUpstreamTimeout     = "upstream_timeout"
	NameUpstreamUnavailable = "upstream_unavailable"
	NameResponseTooLarge    = "response_too_large"
	NameTooManyQueries      = "too_many_concurrent_queries"
)

// TooManyQueries is the wire error for exhausted query slots.
func TooManyQueries() error {
	return newError(CodeTooManyQueries, NameTooManyQueries, "this principal already has the maximum number of queries running; retry shortly").Wire()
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
