package api

import (
	"encoding/json"
	"net/http"

	"github.com/go-chi/chi/v5"
	"github.com/go-chi/chi/v5/middleware"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/catalyst/shield/engine"
	"github.com/catalyst/shield/store"
)

// Server holds shared dependencies for all HTTP handlers.
type Server struct {
	policies       *store.PolicyStore
	audit          *store.AuditWriter
	cache          *engine.Cache
	maskingCache   *engine.MaskingCache
	rowFilterCache *engine.RowFilterCache
	pool           *pgxpool.Pool
}

// NewRouter creates the chi router with all routes and middleware.
func NewRouter(pool *pgxpool.Pool, audit *store.AuditWriter, cache *engine.Cache, maskingCache *engine.MaskingCache, rowFilterCache *engine.RowFilterCache, jwtSecret string) http.Handler {
	s := &Server{
		policies:       store.NewPolicyStore(pool),
		audit:          audit,
		cache:          cache,
		maskingCache:   maskingCache,
		rowFilterCache: rowFilterCache,
		pool:           pool,
	}

	r := chi.NewRouter()
	r.Use(middleware.Logger)
	r.Use(middleware.Recoverer)
	r.Use(middleware.RealIP)
	r.Use(JWTAuth(jwtSecret))

	r.Get("/health", s.handleHealth)
	r.Post("/evaluate", s.handleEvaluate)

	r.Route("/policies", func(r chi.Router) {
		r.Get("/", s.handleListPolicies)
		r.Post("/", s.handleCreatePolicy)
		r.Get("/{id}", s.handleGetPolicy)
		r.Put("/{id}", s.handleUpdatePolicy)
		r.Delete("/{id}", s.handleDeletePolicy)
	})

	r.Get("/audit", s.handleQueryAudit)
	r.Post("/cache/invalidate", s.handleInvalidateCache)

	return r
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	err := s.pool.Ping(r.Context())
	if err != nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]interface{}{
			"status":   "unhealthy",
			"database": "disconnected",
		})
		return
	}
	writeJSON(w, http.StatusOK, map[string]interface{}{
		"status":   "healthy",
		"database": "connected",
	})
}

func (s *Server) handleInvalidateCache(w http.ResponseWriter, r *http.Request) {
	s.cache.Invalidate()
	s.maskingCache.Invalidate()
	s.rowFilterCache.Invalidate()
	writeJSON(w, http.StatusOK, map[string]string{"status": "cache invalidated"})
}

func writeJSON(w http.ResponseWriter, status int, v interface{}) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(v)
}

func writeError(w http.ResponseWriter, status int, message string) {
	writeJSON(w, status, map[string]string{"error": message})
}
