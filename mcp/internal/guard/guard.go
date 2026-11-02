// Package guard installs protocol-level safety middleware on the MCP server.
package guard

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"runtime"
	"strconv"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// Install adds, outermost first: panic recovery, any extra middleware
// (telemetry, so it observes refusals too), refusal of methods for
// capabilities this server never declares, then argument normalization.
func Install(server *mcp.Server, logger *slog.Logger, extra ...mcp.Middleware) {
	chain := append([]mcp.Middleware{recoverPanics(logger)}, extra...)
	server.AddReceivingMiddleware(append(chain, refuseUndeclared, normalizeArguments)...)
}

// undeclaredMethods belong to capabilities the server does not declare
// (spec M9: no prompts, logging or completions; resources are static, so no
// subscribe). The SDK would otherwise answer prompts/* with an empty list,
// which 2026-07-28 forbids (conformance sep-2575-server-declares-prompts-in-discover).
// ping is deliberately absent: 2025-11-25 requires it and the SDK already
// refuses it at 2026-07-28 (owner decision 2026-10-18).
var undeclaredMethods = map[string]bool{
	"prompts/list":          true,
	"prompts/get":           true,
	"logging/setLevel":      true,
	"completion/complete":   true,
	"resources/subscribe":   true,
	"resources/unsubscribe": true,
}

func refuseUndeclared(next mcp.MethodHandler) mcp.MethodHandler {
	return func(ctx context.Context, method string, req mcp.Request) (mcp.Result, error) {
		if undeclaredMethods[method] {
			return nil, &jsonrpc.Error{Code: jsonrpc.CodeMethodNotFound, Message: "method not found: " + strconv.Quote(method)}
		}
		return next(ctx, method, req)
	}
}

// recoverPanics turns a handler panic into a JSON-RPC internal error. The SDK
// runs handlers on goroutines net/http does not recover, so an unrecovered
// panic would end the process. The panic value is not logged: it may carry
// tool arguments.
func recoverPanics(logger *slog.Logger) mcp.Middleware {
	return func(next mcp.MethodHandler) mcp.MethodHandler {
		return func(ctx context.Context, method string, req mcp.Request) (res mcp.Result, err error) {
			defer func() {
				if p := recover(); p != nil {
					logger.Error("handler panic", "method", method, "stack", stackFrames())
					res, err = nil, &jsonrpc.Error{Code: jsonrpc.CodeInternalError, Message: "internal error"}
				}
			}()
			return next(ctx, method, req)
		}
	}
}

// normalizeArguments replaces null or absent tools/call arguments with {}.
// go-sdk v1.8.0 panics applying schema defaults to null arguments.
func normalizeArguments(next mcp.MethodHandler) mcp.MethodHandler {
	return func(ctx context.Context, method string, req mcp.Request) (mcp.Result, error) {
		if call, ok := req.(*mcp.CallToolRequest); ok && call.Params != nil {
			args := bytes.TrimSpace(call.Params.Arguments)
			if len(args) == 0 || string(args) == "null" {
				params := *call.Params
				params.Arguments = json.RawMessage(`{}`)
				normalized := *call
				normalized.Params = &params
				return next(ctx, method, &normalized)
			}
		}
		return next(ctx, method, req)
	}
}

// maxStackFrames bounds the logged panic trace.
const maxStackFrames = 16

// stackFrames returns function names and file:line only — never argument
// words, which debug.Stack would include.
func stackFrames() string {
	pcs := make([]uintptr, maxStackFrames)
	n := runtime.Callers(3, pcs)
	frames := runtime.CallersFrames(pcs[:n])
	var out []string
	for {
		f, more := frames.Next()
		out = append(out, f.Function+" "+f.File+":"+strconv.Itoa(f.Line))
		if !more {
			break
		}
	}
	return strings.Join(out, " < ")
}
