package observe

import (
	"context"
	"net/http"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

const (
	envOTLPEndpoint = "OTEL_EXPORTER_OTLP_ENDPOINT"
	serviceName     = "catalyst-mcp"
	tracerName      = "github.com/SplittingAtom/CatalystPlatform/mcp"
)

// metaTraceKeys are the SEP-414 _meta keys carrying W3C trace context.
var metaTraceKeys = []string{"traceparent", "tracestate", "baggage"}

// ExportEnabled reports whether spans leave the process (spec M15: off
// unless OTEL_EXPORTER_OTLP_ENDPOINT is set).
func ExportEnabled(getenv func(string) string) bool { return getenv(envOTLPEndpoint) != "" }

// SetupTracing installs the W3C propagators and a tracer provider. Spans are
// always created, so trace context continues upstream even when nothing is
// exported; an OTLP/HTTP exporter is attached only when configured.
func SetupTracing(ctx context.Context, getenv func(string) string) (func(context.Context) error, error) {
	return SetupTracingFor(ctx, getenv, serviceName)
}

// SetupTracingFor is SetupTracing with the resource's service.name given
// (foundry-mcp names its own spans).
func SetupTracingFor(ctx context.Context, getenv func(string) string, service string) (func(context.Context) error, error) {
	otel.SetTextMapPropagator(propagation.NewCompositeTextMapPropagator(propagation.TraceContext{}, propagation.Baggage{}))
	res := resource.NewSchemaless(semconv.ServiceName(service))
	opts := []sdktrace.TracerProviderOption{
		sdktrace.WithResource(res),
		sdktrace.WithSampler(sdktrace.ParentBased(sdktrace.AlwaysSample())),
	}
	if ExportEnabled(getenv) {
		exporter, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(getenv(envOTLPEndpoint)))
		if err != nil {
			return nil, err
		}
		opts = append(opts, sdktrace.WithBatcher(exporter))
	}
	tp := sdktrace.NewTracerProvider(opts...)
	otel.SetTracerProvider(tp)
	return tp.Shutdown, nil
}

// extractTrace continues the caller's trace from _meta, falling back to
// W3C headers on the HTTP request.
func extractTrace(ctx context.Context, meta map[string]any, header http.Header) context.Context {
	carrier := propagation.MapCarrier{}
	for _, k := range metaTraceKeys {
		if v, ok := meta[k].(string); ok && v != "" {
			carrier[k] = v
		}
	}
	if len(carrier) == 0 && header != nil {
		for _, k := range metaTraceKeys {
			if v := header.Get(k); v != "" {
				carrier[k] = v
			}
		}
	}
	return otel.GetTextMapPropagator().Extract(ctx, carrier)
}

// InjectTrace writes the current trace context as W3C headers on an upstream request.
func InjectTrace(ctx context.Context, header http.Header) {
	otel.GetTextMapPropagator().Inject(ctx, propagation.HeaderCarrier(header))
}
