package auth

import (
	"context"
	"log/slog"
	"net/http"
)

type contextKey struct{}

// WithCredential returns a context carrying cred.
func WithCredential(ctx context.Context, cred Credential) context.Context {
	return context.WithValue(ctx, contextKey{}, cred)
}

// FromContext returns the request's credential, if one was supplied.
func FromContext(ctx context.Context) (Credential, bool) {
	cred, ok := ctx.Value(contextKey{}).(Credential)
	return cred, ok
}

// RequireSingleCredential rejects two-credential and malformed requests with
// 400 before any JSON-RPC is read, and stores a valid credential in the
// request context. Requests without one pass through unchanged.
func RequireSingleCredential(logger *slog.Logger, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		cred, ok, err := FromHeader(r.Header)
		if err != nil {
			logger.Warn("credential rejected", "reason", err.Error(), "path", r.URL.Path)
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		if ok {
			r = r.WithContext(WithCredential(r.Context(), cred))
		}
		next.ServeHTTP(w, r)
	})
}
