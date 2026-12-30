package config

import (
	"fmt"
	"net/url"
	"regexp"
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
	defaultFoundryGitBaseURL = "https://git.atom.splittingatom.io"
	// defaultFoundryAppsBaseDomain is where application Runtimes serve
	// (<subdomain>.<domain>; compute's COMPUTE_APPS_BASE_DOMAIN default).
	defaultFoundryAppsBaseDomain = "app.foundry.atom.splittingatom.io"
	envFoundryEnableMutations    = "MCP_FOUNDRY_ENABLE_MUTATIONS"
	envFoundryMutationSlots      = "MCP_FOUNDRY_MUTATION_CONCURRENCY"
	envFoundryMutationRate       = "MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE"
	envFoundryLogTailLines       = "MCP_FOUNDRY_LOG_TAIL_LINES"
	envFoundryLogMaxBytes        = "MCP_FOUNDRY_LOG_MAX_BYTES"
	envFoundryGitBaseURL         = "MCP_FOUNDRY_GIT_BASE_URL"
	envFoundryAppsBaseDomain     = "MCP_FOUNDRY_APPS_BASE_DOMAIN"
	envFoundryWorkspaceNSPrefix  = "MCP_FOUNDRY_WORKSPACE_NS_PREFIX"
	envFoundryServingBaseURL     = "MCP_FOUNDRY_SERVING_BASE_URL"
	envFoundryServingPublicURL   = "MCP_FOUNDRY_SERVING_PUBLIC_URL"
	// defaultFoundryServingBaseURL is the Model Serving control plane's
	// in-cluster Service (services/serving); the task tools' model half
	// calls it with the caller's credential.
	defaultFoundryServingBaseURL = "http://serving:8000"
	// defaultFoundryServingPublicURL is where deployed models answer
	// (serving's SERVING_EXTERNAL_BASE default).
	defaultFoundryServingPublicURL = "https://serve.foundry.atom.splittingatom.io"
)

// defaultFoundryWorkspaceNSPrefix is compute's COMPUTE_WORKSPACE_NS_PREFIX
// default: a Runtime lives in namespace <prefix><slug> (core/compute/names.py).
const defaultFoundryWorkspaceNSPrefix = "catalyst-ws-"

// nsPrefixPattern is the start of a DNS label: lower-case, ending in '-'.
var nsPrefixPattern = regexp.MustCompile(`^[a-z][a-z0-9-]{0,30}-$`)

// appsDomainPattern is a lower-case DNS name of at least two labels.
var appsDomainPattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$`)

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
	// AppsBaseDomain is the domain application Runtimes serve under
	// (get_app_url builds https://<subdomain>.<AppsBaseDomain>).
	AppsBaseDomain string
	// WorkspaceNSPrefix is compute's Runtime namespace prefix; the
	// Application Picker derives <prefix><slug> to fetch favicons in-cluster.
	WorkspaceNSPrefix string
	// ServingBaseURL is the Model Serving control plane the model task tools
	// proxy to: http(s)://<host>[:port], no path.
	ServingBaseURL string
	// ServingPublicURL is the public base of deployed models' endpoints
	// (get_deployment builds <base>/<workspace>/<project>/<model>).
	ServingPublicURL string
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
	appsDomain := strings.ToLower(strings.TrimSpace(valueOr(getenv(envFoundryAppsBaseDomain), defaultFoundryAppsBaseDomain)))
	if !appsDomainPattern.MatchString(appsDomain) {
		return Foundry{}, fmt.Errorf("%s must be a DNS name such as app.foundry.example", envFoundryAppsBaseDomain)
	}
	nsPrefix := strings.TrimSpace(valueOr(getenv(envFoundryWorkspaceNSPrefix), defaultFoundryWorkspaceNSPrefix))
	if !nsPrefixPattern.MatchString(nsPrefix) {
		return Foundry{}, fmt.Errorf("%s must be a lower-case namespace prefix ending in '-', such as catalyst-ws-", envFoundryWorkspaceNSPrefix)
	}
	servingBase, err := parseHostURL(envFoundryServingBaseURL, valueOr(getenv(envFoundryServingBaseURL), defaultFoundryServingBaseURL), false)
	if err != nil {
		return Foundry{}, err
	}
	servingPublic, err := parseHostURL(envFoundryServingPublicURL, valueOr(getenv(envFoundryServingPublicURL), defaultFoundryServingPublicURL), true)
	if err != nil {
		return Foundry{}, err
	}
	return Foundry{EnableMutations: enable, MutationConcurrency: int(slots), MutationRatePerMinute: int(rate),
		LogTailLines: int(lines), LogMaxBytes: maxBytes, GitBaseURL: gitBase, AppsBaseDomain: appsDomain,
		WorkspaceNSPrefix: nsPrefix, ServingBaseURL: servingBase, ServingPublicURL: servingPublic}, nil
}

// parseHostURL accepts a URL that is a scheme and host (and optional port)
// only: no path, credentials, query or fragment. httpsOnly is for an address
// that is shown to callers; an in-cluster upstream may be plain http.
func parseHostURL(name, raw string, httpsOnly bool) (string, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || u.Host == "" || u.Opaque != "" || (u.Scheme != "https" && (httpsOnly || u.Scheme != "http")) {
		return "", fmt.Errorf("%s must be a URL of a host, such as %s", name, map[bool]string{true: "https://serve.example", false: "http://serving:8000"}[httpsOnly])
	}
	if (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.User != nil {
		return "", fmt.Errorf("%s must be a host only: no path, query, fragment or userinfo", name)
	}
	return u.Scheme + "://" + u.Host, nil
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
