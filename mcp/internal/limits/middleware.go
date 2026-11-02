package limits

import (
	"log/slog"
	"math"
	"net/http"
	"strconv"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
)

// RateLimit applies the per-principal token bucket after the introspection
// gate: a refused request gets 429 with Retry-After in whole seconds. A
// request without a principal never got past the gate; it is refused.
func RateLimit(rl *RateLimiter, logger *slog.Logger) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			p, ok := introspect.FromContext(r.Context())
			if !ok {
				http.Error(w, "unauthorized", http.StatusUnauthorized)
				return
			}
			if allowed, retry := rl.Allow(p.Sub); !allowed {
				logger.Info("rate limited", "sub", p.Sub)
				w.Header().Set("Retry-After", strconv.Itoa(int(math.Ceil(retry.Seconds()))))
				http.Error(w, "rate limited", http.StatusTooManyRequests)
				return
			}
			next.ServeHTTP(w, r)
		})
	}
}
