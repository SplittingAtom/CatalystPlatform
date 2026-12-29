// Command catalyst-mcp serves the Catalyst MCP server: a thin stateless proxy
// over the Catalyst REST API (spec 0612ef17, docs/mcp/SPEC.md).
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/collectors"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/config"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/health"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/server"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/sqlguard"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/tools"
)

// version is stamped at build time with -ldflags "-X main.version=<sha>".
var version = "dev"

const (
	readHeaderTimeout = 10 * time.Second
	// readTimeout bounds reading one request (headers + body, at most 1 MiB).
	readTimeout   = 30 * time.Second
	idleTimeout   = 120 * time.Second
	shutdownGrace = 25 * time.Second
	// writeSlack lets a response finish after the upstream call times out.
	writeSlack = 15 * time.Second
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	if err := run(logger); err != nil {
		logger.Error("fatal", "error", err.Error())
		os.Exit(1)
	}
}

func run(logger *slog.Logger) error {
	cfg, err := config.Load(os.Getenv)
	if err != nil {
		return err
	}
	shutdownTracing, err := observe.SetupTracing(context.Background(), os.Getenv)
	if err != nil {
		return err
	}
	defer func() { _ = shutdownTracing(context.Background()) }()
	registry := prometheus.NewRegistry()
	registry.MustRegister(collectors.NewGoCollector(), collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}))
	handler, err := buildHandler(cfg, logger, registry)
	if err != nil {
		return err
	}
	srv := &http.Server{
		Addr:              cfg.ListenAddr(),
		Handler:           handler,
		ReadHeaderTimeout: readHeaderTimeout,
		ReadTimeout:       readTimeout,
		WriteTimeout:      cfg.ProxyTimeout + writeSlack,
		IdleTimeout:       idleTimeout,
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	errCh := make(chan error, 1)
	go func() {
		logger.Info("listening", "addr", cfg.ListenAddr(), "upstream", cfg.ProxyBaseURL, "version", version)
		errCh <- srv.ListenAndServe()
	}()

	select {
	case err := <-errCh:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
	}
	logger.Info("shutting down")
	shutdownCtx, cancel := context.WithTimeout(context.Background(), shutdownGrace)
	defer cancel()
	return srv.Shutdown(shutdownCtx)
}

// flightProxy is the DataFusion engine's upstream (rust-flight HTTP), or nil
// when MCP_FLIGHT_BASE_URL resolves to nothing; query_sql_datafusion then
// refuses with a clear error instead of failing at call time.
func flightProxy(cfg config.Config, logger *slog.Logger) *proxy.Client {
	if cfg.FlightBaseURL == "" {
		logger.Warn("DataFusion engine not configured: query_sql_datafusion will refuse")
		return nil
	}
	return proxy.New(proxy.Options{
		BaseURL:          cfg.FlightBaseURL,
		Timeout:          cfg.ProxyTimeout,
		MaxResponseBytes: cfg.MaxResponseBytes,
		Logger:           logger,
		UserAgent:        "catalyst-mcp/" + version,
		// rust-flight runs as several replicas behind a ClusterIP Service:
		// per-request connections spread queries across them (CAT-258).
		DisableKeepAlives: true,
	})
}

// buildHandler wires the process's root handler from cfg: the Catalyst MCP
// server and its tools behind the gate, rate limit and probes.
func buildHandler(cfg config.Config, logger *slog.Logger, registry *prometheus.Registry) (http.Handler, error) {
	checker := health.NewChecker(&http.Client{}, cfg.ProxyBaseURL, cfg.ReadyTimeout).WithPath(cfg.HealthPath)
	metrics := observe.NewMetrics(registry)
	mcpServer := server.NewMCPServer(version, logger, observe.Middleware(metrics, logger))
	toolNames := tools.Register(mcpServer, tools.Deps{
		Proxy: proxy.New(proxy.Options{
			BaseURL:          cfg.ProxyBaseURL,
			Timeout:          cfg.ProxyTimeout,
			MaxResponseBytes: cfg.MaxResponseBytes,
			Logger:           logger,
			UserAgent:        "catalyst-mcp/" + version,
		}),
		Flight:            flightProxy(cfg, logger),
		CheckSelect:       sqlguard.RequireSingleSelect,
		QuerySlots:        limits.NewQuerySlots(cfg.Limits.QuerySlots, cfg.Limits.QueryWait),
		OnNamespacesCache: observe.CacheObserver(metrics.NamespacesCache),
		PreviewMaxRows:    cfg.Limits.PreviewMaxRows,
	})
	metrics.KnowTools(toolNames...)
	gate := introspect.NewGate(
		introspect.NewClient(&http.Client{}, cfg.IntrospectURL, cfg.IntrospectTimeout).WithEdgeSecret(cfg.EdgeProxySecret),
		introspect.NewCache(cfg.IntrospectCacheTTL, cfg.IntrospectCacheEntries, time.Now),
		logger,
	).WithMaxInflight(cfg.IntrospectMaxInflight).WithCacheObserver(observe.CacheObserver(metrics.IntrospectCache))
	// Sign-in (CAT-359): off unless MCP_OAUTH_* is set.
	signIn, err := server.NewSignIn(context.Background(), cfg, mcpServer, "Catalyst", logger)
	if err != nil {
		return nil, err
	}
	var discovery http.Handler
	if signIn != nil {
		gate, discovery = gate.WithSignIn(signIn.Gate), signIn.ProtectedResource
	}
	return server.NewHandler(server.HandlerOptions{
		ProtectedResource: discovery,
		Authenticate:      gate.Wrap,
		Metrics:           promhttp.HandlerFor(registry, promhttp.HandlerOpts{}),
		CountRejections:   observe.CountRejections(metrics),
		RateLimit:         limits.RateLimit(limits.NewRateLimiter(cfg.Limits.RateRPS, cfg.Limits.RateBurst, cfg.Limits.RatePrincipals, time.Now), logger),
		MaxBodyBytes:      cfg.Limits.MaxBodyBytes,
		MCP:               mcpServer,
		Healthz:           health.Healthz,
		Readyz:            checker.Readyz,
		AllowedHosts:      cfg.AllowedHosts,
		Logger:            logger,
	}), nil
}
