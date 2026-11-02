package config

import (
	"fmt"
	"net/url"
	"strconv"
	"strings"
)

const (
	defaultFoundryEnableMutations = true
	defaultFoundryMutationSlots   = 2
	defaultFoundryMutationRate    = 10
	defaultFoundryLogTailLines    = 500
	defaultFoundryLogMaxBytes     = 256 << 10 // 262144
	// defaultFoundryGitBaseURL is the public Forgejo the portal builds clone
	// URLs from (services/workspaces/app/routes/instances.py:202).
	defaultFoundryGitBaseURL  = "https://git.atom.splittingatom.io"
	envFoundryEnableMutations = "MCP_FOUNDRY_ENABLE_MUTATIONS"
	envFoundryMutationSlots   = "MCP_FOUNDRY_MUTATION_CONCURRENCY"
	envFoundryMutationRate    = "MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE"
	envFoundryLogTailLines    = "MCP_FOUNDRY_LOG_TAIL_LINES"
	envFoundryLogMaxBytes     = "MCP_FOUNDRY_LOG_MAX_BYTES"
	envFoundryGitBaseURL      = "MCP_FOUNDRY_GIT_BASE_URL"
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
	// GitBaseURL is the Forgejo base create_runtime builds a Project's clone
	// URL from (<base>/<workspace>/<repo>.git): https://<host>[:port].
	GitBaseURL string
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
	gitBase, err := parseGitBaseURL(valueOr(getenv(envFoundryGitBaseURL), defaultFoundryGitBaseURL))
	if err != nil {
		return Foundry{}, err
	}
	return Foundry{EnableMutations: enable, MutationConcurrency: int(slots), MutationRatePerMinute: int(rate),
		LogTailLines: int(lines), LogMaxBytes: maxBytes, GitBaseURL: gitBase}, nil
}

// parseGitBaseURL accepts an https URL that is a host (and optional port)
// only: no path, credentials, query or fragment. It ends up in every
// Runtime's clone command, so anything else is refused at startup.
func parseGitBaseURL(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.Host == "" || u.Opaque != "" {
		return "", fmt.Errorf("%s must be an https URL of a host, such as https://git.example", envFoundryGitBaseURL)
	}
	if (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.User != nil {
		return "", fmt.Errorf("%s must be a host only: no path, query, fragment or userinfo", envFoundryGitBaseURL)
	}
	return "https://" + u.Host, nil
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
