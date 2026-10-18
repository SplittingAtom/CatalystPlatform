package observe

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"log/slog"
	"net/http"
	"reflect"
	"strconv"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
)

const requestIDBytes = 8

// Middleware is the SDK receiving middleware: one server span (continuing
// the caller's trace), one metric increment and one JSON log line per
// request. It reads only method, tool name and the gate's principal stamp.
func Middleware(m *Metrics, logger *slog.Logger) mcp.Middleware {
	tracer := otel.Tracer(tracerName)
	return func(next mcp.MethodHandler) mcp.MethodHandler {
		return func(ctx context.Context, method string, req mcp.Request) (mcp.Result, error) {
			start := time.Now()
			tool := toolName(req)
			header := headerOf(req)
			ctx = extractTrace(ctx, metaOf(req), header)
			ctx, span := tracer.Start(ctx, spanName(method, tool), trace.WithSpanKind(trace.SpanKindServer),
				trace.WithAttributes(attribute.String("mcp.method.name", method), attribute.String("mcp.tool.name", tool)))
			ctx, rec := withRecord(ctx)

			res, err := next(ctx, method, req)

			outcome := outcomeOf(res, err)
			if err != nil {
				span.SetStatus(codes.Error, outcome)
			}
			span.End()
			upstreamStatus, upstreamDur := rec.snapshot()
			toolLbl := m.toolLabel(tool)
			principalType := principalTypeLabel(header.Get(introspect.PrincipalTypeHeader))
			m.Requests.WithLabelValues(methodLabel(method), toolLbl, principalType, outcome).Inc()
			if upstreamStatus != 0 {
				m.UpstreamDuration.WithLabelValues(toolLbl).Observe(upstreamDur.Seconds())
			}
			if class := ErrorClassOf(err, upstreamStatus, outcome == OutcomeTool); class != "" {
				m.Errors.WithLabelValues(toolLbl, class).Inc()
			}
			level := slog.LevelInfo
			if len(method) > len("notifications/") && method[:len("notifications/")] == "notifications/" {
				level = slog.LevelDebug
			}
			logger.Log(ctx, level, "mcp request",
				"request_id", requestID(),
				"trace_id", span.SpanContext().TraceID().String(),
				"sub", header.Get(introspect.PrincipalHeader),
				"mcp_method", method,
				"tool", tool,
				"duration_ms", time.Since(start).Milliseconds(),
				"outcome", outcome,
				"upstream_status", upstreamStatus,
			)
			return res, err
		}
	}
}

func spanName(method, tool string) string {
	if tool != "" {
		return method + " " + tool
	}
	return method
}

func toolName(req mcp.Request) string {
	if call, ok := req.(*mcp.CallToolRequest); ok && call.Params != nil {
		return call.Params.Name
	}
	return ""
}

func metaOf(req mcp.Request) map[string]any {
	if req == nil {
		return nil
	}
	params := req.GetParams()
	// An absent params member arrives as a typed-nil pointer inside the
	// interface; GetMeta on it would dereference nil.
	if params == nil {
		return nil
	}
	if v := reflect.ValueOf(params); v.Kind() == reflect.Pointer && v.IsNil() {
		return nil
	}
	return params.GetMeta()
}

func headerOf(req mcp.Request) http.Header {
	if req == nil {
		return http.Header{}
	}
	if extra := req.GetExtra(); extra != nil && extra.Header != nil {
		return extra.Header
	}
	return http.Header{}
}

func outcomeOf(res mcp.Result, err error) string {
	if err != nil {
		return OutcomeRPC
	}
	if call, ok := res.(*mcp.CallToolResult); ok && call.IsError {
		return OutcomeTool
	}
	return OutcomeOK
}

func requestID() string {
	b := make([]byte, requestIDBytes)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// CountRejections counts requests the HTTP layer refuses before JSON-RPC
// (400 batch/credential, 401, 413, 429, 503).
func CountRejections(m *Metrics) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			sw := &statusWriter{ResponseWriter: w, code: http.StatusOK}
			next.ServeHTTP(sw, r)
			if isRejection(sw.code) {
				m.Rejections.WithLabelValues(strconv.Itoa(sw.code)).Inc()
			}
		})
	}
}

// statusWriter remembers the status code and keeps streaming working.
type statusWriter struct {
	http.ResponseWriter
	code        int
	wroteHeader bool
}

func (w *statusWriter) WriteHeader(code int) {
	if !w.wroteHeader {
		w.code, w.wroteHeader = code, true
	}
	w.ResponseWriter.WriteHeader(code)
}

func (w *statusWriter) Write(b []byte) (int, error) {
	w.wroteHeader = true
	return w.ResponseWriter.Write(b)
}

// Flush keeps SSE responses streaming through the wrapper.
func (w *statusWriter) Flush() {
	if f, ok := w.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

// Unwrap lets http.ResponseController reach the underlying writer.
func (w *statusWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }
