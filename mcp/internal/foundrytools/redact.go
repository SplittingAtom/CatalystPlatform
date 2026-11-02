package foundrytools

import (
	"regexp"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Redaction has two layers (contract §13):
//
//   - Allow is the allow-list projection every typed output is built from:
//     a field the upstream adds later never reaches the model.
//   - Strip is the recursive deny-list for anything passed through with its
//     original shape: it drops credential-looking keys and key-shaped
//     string values at any depth.
//
// ScrubText additionally rewrites secrets embedded inside free text (status
// messages, crash reasons, log lines). Every function returns a new value
// and never modifies its input.

// Allow returns a new map holding only the listed keys of obj that are
// present. It never returns nil.
func Allow(obj map[string]any, fields []string) map[string]any {
	out := make(map[string]any, len(fields))
	for _, f := range fields {
		if v, ok := obj[f]; ok {
			out[f] = v
		}
	}
	return out
}

// Strip returns a deep copy of v (JSON-decoded maps, slices and scalars)
// without sensitive keys and without key-shaped string values.
func Strip(v any) any {
	switch t := v.(type) {
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, val := range t {
			if sensitiveKey(k, val) || keyShaped(val) {
				continue
			}
			out[k] = Strip(val)
		}
		return out
	case []any:
		out := make([]any, 0, len(t))
		for _, val := range t {
			if keyShaped(val) {
				continue
			}
			out = append(out, Strip(val))
		}
		return out
	default:
		return v
	}
}

// sensitiveExactKeys, sensitivePrefixes and sensitiveFragments are matched
// against the normalised key (lower case, '-' mapped to '_', so X-Api-Key
// and x_api_key are the same key).
var (
	sensitiveExactKeys = []string{"injected_env", "injected", "authorization", "proxy_authorization", "cookie",
		"set_cookie", "open_url", "url", "owner_id", "namespace", "ingress_host", "workspace_url", "app_command",
		"x_api_key"}
	sensitivePrefixes  = []string{"ssh"}
	sensitiveFragments = []string{"token", "secret", "credential", "password", "passwd", "api_key", "apikey",
		"access_key", "private_key", "key_id", "service_account"}
	// usageCountKeys hold token COUNTS (LLM usage), not tokens: they are kept
	// when the value is an object or a number, and stripped as usual when it
	// is a string or a list.
	usageCountKeys = []string{"tokens", "max_tokens", "prompt_tokens", "completion_tokens", "total_tokens",
		"input_tokens", "output_tokens"}
)

func normaliseKey(key string) string {
	return strings.ReplaceAll(strings.ToLower(key), "-", "_")
}

func sensitiveKey(key string, val any) bool {
	k := normaliseKey(key)
	if slices.Contains(usageCountKeys, k) {
		switch val.(type) {
		case map[string]any, float64:
			return false
		}
		return true
	}
	if slices.Contains(sensitiveExactKeys, k) {
		return true
	}
	for _, p := range sensitivePrefixes {
		if strings.HasPrefix(k, p) {
			return true
		}
	}
	for _, f := range sensitiveFragments {
		if strings.Contains(k, f) {
			return true
		}
	}
	return false
}

// keyShaped reports a string value that is itself a credential: a
// Catalyst API key, a bearer header value or a JWT.
func keyShaped(v any) bool {
	s, ok := v.(string)
	if !ok {
		return false
	}
	s = strings.TrimSpace(s)
	return strings.HasPrefix(s, "sk_live_") || strings.HasPrefix(s, "pk_live_") ||
		strings.HasPrefix(strings.ToLower(s), "bearer ") || strings.HasPrefix(s, "eyJ")
}

const redacted = "[REDACTED]"

// secretWord is a key name that says its value is a secret.
const secretWord = `(?:api[_-]?key|password|passwd|secret|token|access[_-]?key|private[_-]?key)`

var scrubRules = []struct {
	re   *regexp.Regexp
	repl string
}{
	// PEM private keys, whole block (or from the BEGIN line to the end of a
	// truncated one).
	{regexp.MustCompile(`(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----`), "[REDACTED PEM]"},
	{regexp.MustCompile(`(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*`), "[REDACTED PEM]"},
	// URL userinfo: https://oauth2:token@git… keeps the scheme and host. The
	// password may contain '/', '%' and '+' but not '@'.
	{regexp.MustCompile(`([A-Za-z][A-Za-z0-9+.\-]*://)(?:[^\s/@:]+:[^\s@]+|[^\s/@]+)@`), "${1}" + redacted + "@"},
	{regexp.MustCompile(`(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+`), "Bearer " + redacted},
	// Authorization: Basic …, also Digest, Negotiate and Token schemes.
	{regexp.MustCompile(`(?i)(\bauthorization\s*[:=]\s*"?(?:basic|digest|negotiate|token)\s+)[^\s",;]+`), "${1}" + redacted},
	{regexp.MustCompile(`\b(?:sk|pk)_live_[A-Za-z0-9_\-]*`), redacted},
	{regexp.MustCompile(`\beyJ[A-Za-z0-9_\-]*\.[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]*)?`), redacted},
	// Provider token prefixes: GitHub, GitLab, AWS key ids, Slack.
	{regexp.MustCompile(`gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+`), redacted},
	{regexp.MustCompile(`glpat-[A-Za-z0-9_\-]+`), redacted},
	{regexp.MustCompile(`\bAKIA[0-9A-Z]{16}\b`), redacted},
	{regexp.MustCompile(`xox[baprs]-[A-Za-z0-9\-]+`), redacted},
	// NAME=value where the name says it is a secret (API_KEY=…, DB_PASSWORD=…).
	{regexp.MustCompile(`(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL)[A-Z0-9_]*)=\S+`), "${1}=" + redacted},
	// key: value, key = value, "key": "value", Python's 'key': 'value' (the
	// repr compute echoes in "Provisioning failed: …") and X-Api-Key: value
	// forms. A quoted value keeps its quotes so the rule is idempotent.
	{regexp.MustCompile(`(?i)(` + secretWord + `['"]?\s*[:=]\s*)"[^"]*"`), `${1}"` + redacted + `"`},
	{regexp.MustCompile(`(?i)(` + secretWord + `['"]?\s*[:=]\s*)'[^']*'`), `${1}'` + redacted + `'`},
	{regexp.MustCompile(`(?i)(` + secretWord + `['"]?\s*[:=]\s*)[^"'\s,;]+`), "${1}" + redacted},
	// CLI form: --password value, --api-key value.
	{regexp.MustCompile(`(?i)(--(?:[a-z]+-)*` + secretWord + `\s+)"[^"]*"`), `${1}"` + redacted + `"`},
	{regexp.MustCompile(`(?i)(--(?:[a-z]+-)*` + secretWord + `\s+)[^"\s]\S*`), "${1}" + redacted},
}

// ScrubText replaces secrets embedded in free text with [REDACTED].
func ScrubText(s string) string {
	for _, r := range scrubRules {
		s = r.re.ReplaceAllString(s, r.repl)
	}
	return s
}

// ansiEscape matches CSI and OSC terminal sequences.
var ansiEscape = regexp.MustCompile(`\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?`)

// hidden reports characters that render as nothing or reorder text: C0/C1
// controls and Unicode format characters (zero-width space and joiner, bidi
// controls, tag characters, BOM). They are dropped BEFORE scrubbing, so a
// secret split by one is rejoined and caught.
func hidden(r rune) bool { return unicode.IsControl(r) || unicode.Is(unicode.Cf, r) }

// cleanLine makes untrusted single-line text safe to show: valid UTF-8, no
// terminal escapes, control or format characters (line breaks become
// spaces), secrets scrubbed, at most maxRunes runes (an ellipsis marks a cut).
func cleanLine(s string, maxRunes int) string {
	s = strings.ToValidUTF8(s, "�")
	s = ansiEscape.ReplaceAllString(s, "")
	s = strings.Map(func(r rune) rune {
		switch {
		case r == '\n' || r == '\r' || r == '\t':
			return ' '
		case hidden(r):
			return -1
		}
		return r
	}, s)
	s = strings.TrimSpace(ScrubText(s))
	if utf8.RuneCountInString(s) > maxRunes {
		s = string([]rune(s)[:maxRunes]) + "…"
	}
	return s
}

// sanitizeBlock is the multi-line cleaning shared by cleanBlock and
// cleanHead: newlines and tabs survive, everything hidden goes, secrets are
// scrubbed. Scrubbing happens on the whole text, before any cut, so a secret
// straddling the cut leaves no fragment.
func sanitizeBlock(s string) string {
	s = strings.ToValidUTF8(s, "�")
	s = ansiEscape.ReplaceAllString(s, "")
	s = strings.Map(func(r rune) rune {
		if r != '\n' && r != '\t' && hidden(r) {
			return -1
		}
		return r
	}, s)
	return ScrubText(s)
}

// cleanBlock is cleanLine for multi-line text such as log output: newlines
// and tabs survive, and the result keeps the LAST maxBytes bytes (the end of
// a crash log is what explains it), cut at a line or rune boundary.
func cleanBlock(s string, maxBytes int) (string, bool) {
	s = sanitizeBlock(s)
	if len(s) <= maxBytes {
		return s, false
	}
	tail := s[len(s)-maxBytes:]
	if i := strings.IndexByte(tail, '\n'); i >= 0 && i < len(tail)-1 {
		tail = tail[i+1:]
	}
	for len(tail) > 0 && !utf8.RuneStart(tail[0]) {
		tail = tail[1:]
	}
	return tail, true
}

// cleanHead is cleanBlock keeping the FIRST maxBytes bytes, cut at a rune
// boundary, with a marker. It is for text whose beginning explains it, such
// as an error message.
func cleanHead(s string, maxBytes int) string {
	s = sanitizeBlock(s)
	if len(s) <= maxBytes {
		return s
	}
	head := s[:maxBytes]
	for len(head) > 0 && !utf8.ValidString(head) {
		head = head[:len(head)-1]
	}
	return head + "…[truncated]"
}
