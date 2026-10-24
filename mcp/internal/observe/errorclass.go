package observe

import (
	"errors"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

// Error classes of catalyst_mcp_errors_total. The soak error rate (spec §9)
// counts proxy, internal and upstream_5xx; upstream_4xx, client and
// throttled are the caller's or a limit's doing.
const (
	ErrorClassUpstream4xx = "upstream_4xx"
	ErrorClassUpstream5xx = "upstream_5xx"
	ErrorClassClient      = "client"
	ErrorClassProxy       = "proxy"
	ErrorClassThrottled   = "throttled"
	ErrorClassInternal    = "internal"
)

// Proxy JSON-RPC codes (see internal/proxy/errors.go); duplicated here so
// observe does not import proxy.
const (
	codeUpstreamTimeout     = -32010
	codeUpstreamUnavailable = -32011
	codeResponseTooLarge    = -32012
	codeTooManyQueries      = -32013
	codeRateLimited         = -32014
)

// ErrorClassOf classes one request's failure; "" means it succeeded.
// upstreamStatus is the last REST status the tool saw (0 = none) and
// toolError reports an isError tool result.
func ErrorClassOf(err error, upstreamStatus int, toolError bool) string {
	if err != nil {
		var rpc *jsonrpc.Error
		if !errors.As(err, &rpc) {
			return ErrorClassInternal
		}
		switch rpc.Code {
		case codeUpstreamTimeout, codeUpstreamUnavailable, codeResponseTooLarge:
			return ErrorClassProxy
		case codeTooManyQueries, codeRateLimited:
			return ErrorClassThrottled
		case jsonrpc.CodeInternalError:
			return ErrorClassInternal
		default:
			return ErrorClassClient
		}
	}
	if !toolError {
		return ""
	}
	switch {
	case upstreamStatus >= 500:
		return ErrorClassUpstream5xx
	case upstreamStatus >= 400:
		return ErrorClassUpstream4xx
	default:
		return ErrorClassClient // refused locally before any upstream call
	}
}
