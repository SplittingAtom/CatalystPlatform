package config

import (
	"os"
	"strconv"
)

// Config holds all configuration for the Shield service.
type Config struct {
	DatabaseURL string
	Port        int
	CacheTTL    int
	JWTSecret   string
	AuditBatch  int
	AuditFlush  int
}

// Load reads configuration from environment variables with sensible defaults.
func Load() Config {
	return Config{
		DatabaseURL: envStr("DATABASE_URL", "postgres://postgres:postgres@localhost:5433/postgres"),
		Port:        envInt("PORT", 8818),
		CacheTTL:    envInt("CACHE_TTL", 300),
		JWTSecret:   envStr("SUPABASE_JWT_SECRET", ""),
		AuditBatch:  envInt("AUDIT_BATCH_SIZE", 50),
		AuditFlush:  envInt("AUDIT_FLUSH_SECONDS", 5),
	}
}

func envStr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func envInt(key string, fallback int) int {
	if v := os.Getenv(key); v != "" {
		n, err := strconv.Atoi(v)
		if err == nil {
			return n
		}
	}
	return fallback
}
