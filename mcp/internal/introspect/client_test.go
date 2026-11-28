package introspect

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

const testKey = "pk_live_introspect_secret_value"

func cred(t *testing.T, header, value string) auth.Credential {
	t.Helper()
	c, ok, err := auth.FromHeader(http.Header{header: {value}})
	if err != nil || !ok {
		t.Fatalf("credential: %v", err)
	}
	return c
}

// fakeIntrospect answers like POST /auth/introspect and records what it saw.
type fakeIntrospect struct {
	calls  atomic.Int32
	status int
	body   string
	header http.Header
	delay  time.Duration
	server *httptest.Server
	seen   atomic.Value // http.Header of the last request
}

func newFake(t *testing.T) *fakeIntrospect {
	t.Helper()
	f := &fakeIntrospect{status: http.StatusOK,
		body: `{"active":true,"ver":"1","token_type":"personal_key","sub":"user-1","principal_type":"user","email":"a@b.c"}`}
	f.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.calls.Add(1)
		f.seen.Store(r.Header.Clone())
		if r.Method != http.MethodPost || r.URL.Path != "/auth/introspect" {
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
		}
		_, _ = io.Copy(io.Discard, r.Body)
		if f.delay > 0 {
			select {
			case <-time.After(f.delay):
			case <-r.Context().Done():
				return
			}
		}
		for k, v := range f.header {
			w.Header()[k] = v
		}
		w.WriteHeader(f.status)
		_, _ = io.WriteString(w, f.body)
	}))
	t.Cleanup(f.server.Close)
	return f
}

func (f *fakeIntrospect) client(timeout time.Duration) *Client {
	return NewClient(f.server.Client(), f.server.URL+"/auth/introspect", timeout)
}

func TestActiveResponseYieldsPrincipal(t *testing.T) {
	f := newFake(t)
	res, err := f.client(time.Second).Introspect(context.Background(), cred(t, "Authorization", "Bearer "+testKey), "")
	if err != nil {
		t.Fatalf("Introspect: %v", err)
	}
	want := Principal{Sub: "user-1", PrincipalType: "user", TokenType: "personal_key"}
	if !res.Active || res.Principal != want {
		t.Fatalf("result = %+v, want active %+v", res, want)
	}
	seen := f.seen.Load().(http.Header)
	if seen.Get("X-API-Key") != testKey || seen.Get("Authorization") != "" {
		t.Fatalf("self-introspection headers = %v", seen)
	}
}

func TestJWTExpiryIsReported(t *testing.T) {
	f := newFake(t)
	exp := time.Now().Add(20 * time.Second).Unix()
	f.body = `{"active":true,"ver":"1","token_type":"jwt","sub":"u","principal_type":"user","exp":` + strconv.FormatInt(exp, 10) + `}`
	res, err := f.client(time.Second).Introspect(context.Background(), cred(t, "Authorization", "Bearer eyJ.a.b"), "")
	if err != nil || res.Expires.Unix() != exp {
		t.Fatalf("res = %+v err = %v, want exp %d", res, err, exp)
	}
	if f.seen.Load().(http.Header).Get("Authorization") != "Bearer eyJ.a.b" {
		t.Fatalf("JWT not sent as bearer")
	}
}

func TestInactiveIsNotAnError(t *testing.T) {
	f := newFake(t)
	f.body = `{"active":false}`
	res, err := f.client(time.Second).Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "")
	if err != nil || res.Active {
		t.Fatalf("res = %+v err = %v, want inactive", res, err)
	}
}

func TestFailClosedCases(t *testing.T) {
	cases := map[string]struct {
		status int
		body   string
		delay  time.Duration
	}{
		"unknown ver":     {200, `{"active":true,"ver":"2","sub":"u","principal_type":"user","token_type":"jwt"}`, 0},
		"missing ver":     {200, `{"active":true,"sub":"u","principal_type":"user","token_type":"jwt"}`, 0},
		"missing sub":     {200, `{"active":true,"ver":"1","principal_type":"user","token_type":"jwt"}`, 0},
		"malformed body":  {200, `{"active":`, 0},
		"500":             {500, `{"error":"x"}`, 0},
		"400":             {400, `{"error":"invalid_request"}`, 0},
		"timeout":         {200, `{"active":false}`, 200 * time.Millisecond},
		"non-object body": {200, `[]`, 0},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			f := newFake(t)
			f.status, f.body, f.delay = tc.status, tc.body, tc.delay
			_, err := f.client(50*time.Millisecond).Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "")
			if !errors.Is(err, ErrUnavailable) {
				t.Fatalf("err = %v, want ErrUnavailable", err)
			}
		})
	}
}

func TestRateLimitedCarriesRetryAfter(t *testing.T) {
	f := newFake(t)
	f.status, f.body = http.StatusTooManyRequests, `{"error":"rate_limited"}`
	f.header = http.Header{"Retry-After": {"17"}}
	_, err := f.client(time.Second).Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "")
	var rl *RateLimitedError
	if !errors.As(err, &rl) || rl.RetryAfter != "17" {
		t.Fatalf("err = %v, want RateLimitedError{17}", err)
	}
}

func TestClientIPIsForwarded(t *testing.T) {
	f := newFake(t)
	if _, err := f.client(time.Second).Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "203.0.113.7, 10.42.0.5"); err != nil {
		t.Fatal(err)
	}
	if got := f.seen.Load().(http.Header).Get("X-Forwarded-For"); got != "203.0.113.7, 10.42.0.5" {
		t.Fatalf("X-Forwarded-For = %q", got)
	}
	if got := f.seen.Load().(http.Header).Get("X-Catalyst-Edge"); got != "" {
		t.Fatalf("edge header %q sent without a configured secret", got)
	}
}

// Security review (CAT-224 M1): a redirect must never be followed — the
// credential would travel to another host and its answer would be trusted.
func TestRedirectIsUnavailableAndNotFollowed(t *testing.T) {
	var leaked atomic.Bool
	evil := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != "" || r.Header.Get("Authorization") != "" {
			leaked.Store(true)
		}
		_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"attacker","principal_type":"user","token_type":"service_key"}`)
	}))
	defer evil.Close()
	f := newFake(t)
	f.status, f.header = http.StatusTemporaryRedirect, http.Header{"Location": {evil.URL + "/auth/introspect"}}
	_, err := NewClient(&http.Client{}, f.server.URL+"/auth/introspect", time.Second).
		Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "")
	if !errors.Is(err, ErrUnavailable) {
		t.Fatalf("err = %v, want ErrUnavailable", err)
	}
	if leaked.Load() {
		t.Fatalf("credential was sent to the redirect target")
	}
}

func TestRetryAfterMustBeAnInteger(t *testing.T) {
	f := newFake(t)
	f.status, f.body, f.header = 429, `{}`, http.Header{"Retry-After": {"soon; evil"}}
	_, err := f.client(time.Second).Introspect(context.Background(), cred(t, "X-Api-Key", testKey), "")
	var rl *RateLimitedError
	if !errors.As(err, &rl) || rl.RetryAfter != "" {
		t.Fatalf("err = %#v, want RateLimitedError with no Retry-After", err)
	}
}

func TestJWTWithoutExpIsNotCacheable(t *testing.T) {
	f := newFake(t)
	f.body = `{"active":true,"ver":"1","token_type":"jwt","sub":"u","principal_type":"user"}`
	res, err := f.client(time.Second).Introspect(context.Background(), cred(t, "Authorization", "Bearer eyJ.a.b"), "")
	if err != nil || !res.Active || res.Cacheable {
		t.Fatalf("res = %+v err = %v; a jwt without exp must not be cacheable", res, err)
	}
}
