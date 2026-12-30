// Command foundry-mcp serves the Foundry MCP server: a thin stateless proxy
// over the Catalyst Foundry compute service. It shares catalyst-mcp's HTTP
// surface (credential gate, introspection, rate limit, probes, metrics) and
// differs in its upstream, its wire identity and its tools.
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
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/foundrytools"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/health"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/server"
)

// version is stamped at build time with -ldflags "-X main.version=<sha>".
var version = "dev"

const (
	serviceName       = "foundry-mcp"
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
	cfg, err := config.LoadWith(os.Getenv, config.FoundryDefaults())
	if err != nil {
		return err
	}
	shutdownTracing, err := observe.SetupTracingFor(context.Background(), os.Getenv, serviceName)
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
	return serve(srv, logger, cfg)
}

// newHandler wires the process's root handler from cfg: the Foundry MCP
// server and its tools behind the shared gate, rate limit and probes.
func newHandler(cfg config.Config, logger *slog.Logger, registry *prometheus.Registry) http.Handler {
	handler, err := buildHandler(cfg, logger, registry)
	if err != nil {
		panic(err) // only sign-in wiring can fail, and only at startup
	}
	return handler
}

func buildHandler(cfg config.Config, logger *slog.Logger, registry *prometheus.Registry) (http.Handler, error) {
	metrics := observe.NewMetrics(registry)
	mcpServer := server.NewServer(server.FoundryIdentity(), version, logger, observe.Middleware(metrics, logger))
	toolNames := foundrytools.Register(mcpServer, foundrytools.Deps{
		Proxy: proxy.New(proxy.Options{
			BaseURL:          cfg.ProxyBaseURL,
			Timeout:          cfg.ProxyTimeout,
			MaxResponseBytes: cfg.MaxResponseBytes,
			Logger:           logger,
			UserAgent:        serviceName + "/" + version,
		}),
		// The Model Serving control plane, for the model half of the task
		// tools (CAT-393). Same credential, same limits, its own address.
		Serving: proxy.New(proxy.Options{
			BaseURL:          cfg.Foundry.ServingBaseURL,
			Timeout:          cfg.ProxyTimeout,
			MaxResponseBytes: cfg.MaxResponseBytes,
			Logger:           logger,
			UserAgent:        serviceName + "/" + version,
		}),
		ServingPublicURL: cfg.Foundry.ServingPublicURL,
		MutationSlots:    limits.NewQuerySlots(cfg.Foundry.MutationConcurrency, cfg.Limits.QueryWait),
		MutationRate: limits.NewWindowLimiter(cfg.Foundry.MutationRatePerMinute, time.Minute,
			cfg.Limits.RatePrincipals, time.Now),
		EnableMutations: cfg.Foundry.EnableMutations,
		GitBaseURL:      cfg.Foundry.GitBaseURL,
		AppsBaseDomain:  cfg.Foundry.AppsBaseDomain,
		Icons:           foundrytools.NewIconFetcher(cfg.Foundry.WorkspaceNSPrefix),
		LogTailLines:    cfg.Foundry.LogTailLines,
		LogMaxBytes:     cfg.Foundry.LogMaxBytes,
	})
	metrics.KnowTools(toolNames...)
	gate := introspect.NewGate(
		introspect.NewClient(&http.Client{}, cfg.IntrospectURL, cfg.IntrospectTimeout).WithEdgeSecret(cfg.EdgeProxySecret),
		introspect.NewCache(cfg.IntrospectCacheTTL, cfg.IntrospectCacheEntries, time.Now),
		logger,
	).WithMaxInflight(cfg.IntrospectMaxInflight).WithCacheObserver(observe.CacheObserver(metrics.IntrospectCache))
	// Sign-in (CAT-359): off unless MCP_OAUTH_* is set.
	signIn, err := server.NewSignIn(context.Background(), cfg, mcpServer, "Catalyst Foundry", logger)
	if err != nil {
		return nil, err
	}
	var discovery http.Handler
	if signIn != nil {
		gate, discovery = gate.WithSignIn(signIn.Gate), signIn.ProtectedResource
	}
	checker := health.NewChecker(&http.Client{}, cfg.ProxyBaseURL, cfg.ReadyTimeout).WithPath(cfg.HealthPath)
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

// serve runs srv until it fails or SIGINT/SIGTERM arrives, then drains it.
func serve(srv *http.Server, logger *slog.Logger, cfg config.Config) error {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	errCh := make(chan error, 1)
	go func() {
		logger.Info("listening", "addr", cfg.ListenAddr(), "upstream", cfg.ProxyBaseURL,
			"introspect", cfg.IntrospectURL, "mutations", cfg.Foundry.EnableMutations, "version", version)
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
