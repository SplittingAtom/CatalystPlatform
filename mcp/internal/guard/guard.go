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

// Install adds, outermost first: panic recovery, then argument normalization.
func Install(server *mcp.Server, logger *slog.Logger) {
	server.AddReceivingMiddleware(recoverPanics(logger), normalizeArguments)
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
