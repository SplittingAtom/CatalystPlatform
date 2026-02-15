package api

import (
	"context"
	"net/http"
	"strings"

	"github.com/golang-jwt/jwt/v5"
)

type contextKey string

const (
	contextKeyUserID    contextKey = "user_id"
	contextKeyUserEmail contextKey = "user_email"
	contextKeyUserRole  contextKey = "user_role"
)

// UserIDFromContext extracts the authenticated user ID from the request context.
func UserIDFromContext(ctx context.Context) string {
	if v, ok := ctx.Value(contextKeyUserID).(string); ok {
		return v
	}
	return ""
}

// UserEmailFromContext extracts the authenticated user email from the request context.
func UserEmailFromContext(ctx context.Context) string {
	if v, ok := ctx.Value(contextKeyUserEmail).(string); ok {
		return v
	}
	return ""
}

// JWTAuth returns middleware that validates JWT tokens using the given secret.
// The /health and /evaluate endpoints are excluded from authentication.
func JWTAuth(secret string) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			path := r.URL.Path

			// Skip auth for health and evaluate endpoints.
			if path == "/health" || path == "/evaluate" {
				next.ServeHTTP(w, r)
				return
			}

			// If no secret is configured, skip validation.
			if secret == "" {
				next.ServeHTTP(w, r)
				return
			}

			authHeader := r.Header.Get("Authorization")
			if authHeader == "" {
				writeError(w, http.StatusUnauthorized, "missing Authorization header")
				return
			}

			tokenStr := strings.TrimPrefix(authHeader, "Bearer ")
			if tokenStr == authHeader {
				writeError(w, http.StatusUnauthorized, "invalid Authorization header format")
				return
			}

			token, err := jwt.Parse(tokenStr, func(t *jwt.Token) (interface{}, error) {
				if _, ok := t.Method.(*jwt.SigningMethodHMAC); !ok {
					return nil, jwt.ErrSignatureInvalid
				}
				return []byte(secret), nil
			})
			if err != nil || !token.Valid {
				writeError(w, http.StatusUnauthorized, "invalid or expired token")
				return
			}

			claims, ok := token.Claims.(jwt.MapClaims)
			if !ok {
				writeError(w, http.StatusUnauthorized, "invalid token claims")
				return
			}

			ctx := r.Context()

			if sub, ok := claims["sub"].(string); ok {
				ctx = context.WithValue(ctx, contextKeyUserID, sub)
			}
			if email, ok := claims["email"].(string); ok {
				ctx = context.WithValue(ctx, contextKeyUserEmail, email)
			}
			if role, ok := claims["role"].(string); ok {
				ctx = context.WithValue(ctx, contextKeyUserRole, role)
			}

			next.ServeHTTP(w, r.WithContext(ctx))
		})
	}
}
