package config

import (
	"fmt"
	"strconv"
	"strings"
)

const (
	defaultFoundryEnableMutations = true
	defaultFoundryMutationSlots   = 2
	defaultFoundryMutationRate    = 10
	defaultFoundryLogTailLines    = 500
	defaultFoundryLogMaxBytes     = 256 << 10 // 262144
	envFoundryEnableMutations     = "MCP_FOUNDRY_ENABLE_MUTATIONS"
	envFoundryMutationSlots       = "MCP_FOUNDRY_MUTATION_CONCURRENCY"
	envFoundryMutationRate        = "MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE"
	envFoundryLogTailLines        = "MCP_FOUNDRY_LOG_TAIL_LINES"
	envFoundryLogMaxBytes         = "MCP_FOUNDRY_LOG_MAX_BYTES"
)

// Foundry are the foundry-mcp-only knobs.
type Foundry struct {
	// EnableMutations registers the mutating tool groups (kill switch).
	EnableMutations bool
	// MutationConcurrency caps concurrent mutating calls per principal.
	MutationConcurrency int
	// MutationRatePerMinute caps mutating calls per principal per minute.
	MutationRatePerMinute int
	// LogTailLines caps the lines a log tool returns.
	LogTailLines int
	// LogMaxBytes caps the bytes a log tool returns.
	LogMaxBytes int64
}

// foundryConfig reads the MCP_FOUNDRY_* knobs, or returns the zero Foundry
// (without reading them) for a profile that does not use them.
func (d Defaults) foundryConfig(getenv func(string) string) (Foundry, error) {
	if !d.Foundry {
		return Foundry{}, nil
	}
	enable, err := parseBool(envFoundryEnableMutations, getenv(envFoundryEnableMutations), defaultFoundryEnableMutations)
	if err != nil {
		return Foundry{}, err
	}
	slots, err := parsePositiveInt(envFoundryMutationSlots, getenv(envFoundryMutationSlots), defaultFoundryMutationSlots)
	if err != nil {
		return Foundry{}, err
	}
	rate, err := parsePositiveInt(envFoundryMutationRate, getenv(envFoundryMutationRate), defaultFoundryMutationRate)
	if err != nil {
		return Foundry{}, err
	}
	lines, err := parsePositiveInt(envFoundryLogTailLines, getenv(envFoundryLogTailLines), defaultFoundryLogTailLines)
	if err != nil {
		return Foundry{}, err
	}
	maxBytes, err := parsePositiveInt(envFoundryLogMaxBytes, getenv(envFoundryLogMaxBytes), defaultFoundryLogMaxBytes)
	if err != nil {
		return Foundry{}, err
	}
	return Foundry{EnableMutations: enable, MutationConcurrency: int(slots), MutationRatePerMinute: int(rate),
		LogTailLines: int(lines), LogMaxBytes: maxBytes}, nil
}

func parseBool(name, raw string, fallback bool) (bool, error) {
	if strings.TrimSpace(raw) == "" {
		return fallback, nil
	}
	v, err := strconv.ParseBool(strings.TrimSpace(raw))
	if err != nil {
		return false, fmt.Errorf("%s must be a boolean, got %q", name, raw)
	}
	return v, nil
}
