// Package auth parses the caller's single credential (spec M18). It makes no
// authorization decision: the REST API does that on every proxied call.
package auth

import (
	"errors"
	"log/slog"
	"net/http"
	"strings"
)

// Kind is how a credential is forwarded upstream.
type Kind int

const (
	// KindAPIKey is an sk_live_/pk_live_ key, forwarded as X-API-Key.
	KindAPIKey Kind = iota + 1
	// KindBearer is anything else (a GoTrue JWT today), forwarded as Authorization: Bearer.
	KindBearer
)

func (k Kind) String() string {
	switch k {
	case KindAPIKey:
		return "api_key"
	case KindBearer:
		return "bearer"
	default:
		return "none"
	}
}

const (
	headerAPIKey        = "X-API-Key"
	headerAuthorization = "Authorization"
	bearerScheme        = "bearer"
	redacted            = "[redacted]"
)

// keyPrefixes identify Catalyst API keys (service accounts, personal keys).
var keyPrefixes = [...]string{"sk_live_", "pk_live_"}

var (
	// ErrTwoCredentials is returned when the request carries two different credentials.
	ErrTwoCredentials = errors.New("two credentials supplied")
	// ErrMalformedCredential is returned for an empty value, a non-Bearer
	// Authorization scheme, or a value with control characters.
	ErrMalformedCredential = errors.New("malformed credential")
)

// Credential is one validated caller credential. Its value is unexported and
// every formatting path prints a redaction, so it cannot reach a log by accident.
type Credential struct {
	value string
	kind  Kind
}

// Kind reports how the credential is forwarded.
func (c Credential) Kind() Kind { return c.kind }

// String implements fmt.Stringer without revealing the value.
func (c Credential) String() string { return redacted }

// GoString implements fmt.GoStringer without revealing the value.
func (c Credential) GoString() string { return redacted }

// LogValue implements slog.LogValuer without revealing the value.
func (c Credential) LogValue() slog.Value {
	return slog.GroupValue(slog.String("kind", c.kind.String()))
}

// Secret returns the raw value for hashing or upstream use. Never log it.
func (c Credential) Secret() string { return c.value }

// Apply sets exactly one normalized credential header on h.
func (c Credential) Apply(h http.Header) {
	h.Del(headerAPIKey)
	h.Del(headerAuthorization)
	switch c.kind {
	case KindAPIKey:
		h.Set(headerAPIKey, c.value)
	case KindBearer:
		h.Set(headerAuthorization, "Bearer "+c.value)
	}
}

// FromHeader extracts the request's credential. ok is false when there is
// none; the introspection gate (CAT-224) turns that into a 401.
func FromHeader(h http.Header) (cred Credential, ok bool, err error) {
	values, err := candidateValues(h)
	if err != nil || len(values) == 0 {
		return Credential{}, false, err
	}
	first := values[0]
	for _, v := range values[1:] {
		if v != first {
			return Credential{}, false, ErrTwoCredentials
		}
	}
	return Credential{value: first, kind: classify(first)}, true, nil
}

func candidateValues(h http.Header) ([]string, error) {
	var values []string
	for _, raw := range h.Values(headerAPIKey) {
		v, err := cleanValue(raw)
		if err != nil {
			return nil, err
		}
		values = append(values, v)
	}
	for _, raw := range h.Values(headerAuthorization) {
		scheme, token, found := strings.Cut(strings.TrimSpace(raw), " ")
		if !found || !strings.EqualFold(scheme, bearerScheme) {
			return nil, ErrMalformedCredential
		}
		v, err := cleanValue(token)
		if err != nil {
			return nil, err
		}
		values = append(values, v)
	}
	return values, nil
}

func cleanValue(raw string) (string, error) {
	v := strings.TrimSpace(raw)
	if v == "" || strings.ContainsFunc(v, isControlOrSpace) {
		return "", ErrMalformedCredential
	}
	return v, nil
}

func isControlOrSpace(r rune) bool { return r <= ' ' || r == 0x7f }

func classify(v string) Kind {
	for _, p := range keyPrefixes {
		if strings.HasPrefix(v, p) {
			return KindAPIKey
		}
	}
	return KindBearer
}
