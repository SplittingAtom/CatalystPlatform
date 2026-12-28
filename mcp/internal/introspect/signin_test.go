package introspect

import (
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// Sign-in at the gate (CAT-359). The fake below plays Catalyst's API: it
// answers POST /auth/introspect and POST /oauth/token and records what the
// gate sent, so the tests can show the gate names itself, checks the
// audience, exchanges the token and never passes it on.

const (
	signInResource = "https://mcp.example.test/mcp"
	signInToken    = "cmcp_at_sign_in_token_value_0001"
	signInToken2   = "cmcp_at_sign_in_token_value_0002"
	internalToken  = "cmcp_it_internal_token_value_0001"
	serviceKey     = "sk_live_mcp_server_service_key"
	metadataURL    = "https://mcp.example.test/.well-known/oauth-protected-resource/mcp"
)

type signInAPI struct {
	t  *testing.T
	mu sync.Mutex
	// introspect answers by credential; missing means inactive.
	answers map[string]string
	// what the gate sent.
	introspectBodies []string
	introspectCalls  int
	exchangeForms    []url.Values
	exchangeKeys     []string
	// exchange behaviour.
	exchangeStatus int
	exchangeBody   string
	exchangeHeader http.Header
	issued         int
	// introspectStatus, when set, replaces the introspection answer.
	introspectStatus int
	introspectHeader http.Header
	redirectHits     int
	server           *httptest.Server
}

func signInAnswer(scope, aud string) string {
	return `{"active":true,"ver":"1","token_type":"mcp_oauth","sub":"user-7","principal_type":"user",` +
		`"aud":"` + aud + `","client_id":"https://client.example/meta.json","oauth_scope":"` + scope + `","exp":4102444800}`
}

func newSignInAPI(t *testing.T) *signInAPI {
	t.Helper()
	f := &signInAPI{t: t, answers: map[string]string{
		signInToken: signInAnswer("read write", signInResource),
		testKey:     `{"active":true,"ver":"1","token_type":"personal_key","sub":"user-1","principal_type":"user"}`,
	}}
	f.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		defer f.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/auth/introspect":
			f.introspectCalls++
			f.introspectBodies = append(f.introspectBodies, string(raw))
			if f.introspectStatus != 0 {
				for k, v := range f.introspectHeader {
					w.Header()[k] = v
				}
				w.WriteHeader(f.introspectStatus)
				return
			}
			secret := r.Header.Get("X-API-Key")
			if secret == "" {
				secret = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
			}
			if body, ok := f.answers[secret]; ok {
				_, _ = io.WriteString(w, body)
				return
			}
			_, _ = io.WriteString(w, `{"active":false}`)
		case "/oauth/token":
			form, _ := url.ParseQuery(string(raw))
			f.exchangeForms = append(f.exchangeForms, form)
			f.exchangeKeys = append(f.exchangeKeys, r.Header.Get("X-API-Key"))
			for k, v := range f.exchangeHeader {
				w.Header()[k] = v
			}
			if f.exchangeStatus != 0 {
				w.WriteHeader(f.exchangeStatus)
				_, _ = io.WriteString(w, f.exchangeBody)
				return
			}
			f.issued++
			_, _ = io.WriteString(w, `{"access_token":"`+internalToken+`","token_type":"Bearer","expires_in":300,`+
				`"issued_token_type":"urn:ietf:params:oauth:token-type:access_token"}`)
		case "/redirected":
			f.redirectHits++
			_, _ = io.WriteString(w, `{"access_token":"`+internalToken+`","token_type":"Bearer","expires_in":300}`)
		default:
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(f.server.Close)
	return f
}

func (f *signInAPI) set(fn func()) {
	f.mu.Lock()
	defer f.mu.Unlock()
	fn()
}

func (f *signInAPI) exchanges() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.exchangeForms)
}

func (f *signInAPI) introspections() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.introspectCalls
}

// downstream records what the gate handed to the MCP handler.
type downstream struct {
	called  int
	headers http.Header
	body    string
	cred    auth.Credential
}

func (d *downstream) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		d.called++
		d.headers = r.Header.Clone()
		raw, _ := io.ReadAll(r.Body)
		d.body = string(raw)
		d.cred, _ = auth.FromContext(r.Context())
		w.WriteHeader(http.StatusOK)
	})
}

type signInStack struct {
	handler http.Handler
	down    *downstream
	logs    *bytes.Buffer
	clock   *stepClock
}

type stepClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *stepClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *stepClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

var readOnlyTools = map[string]bool{"list_things": true}

// newSignInStack builds the gate with sign-in on (or off when on is false).
func newSignInStack(t *testing.T, f *signInAPI, on bool) *signInStack {
	t.Helper()
	logs := &bytes.Buffer{}
	logger := slog.New(slog.NewJSONHandler(logs, &slog.HandlerOptions{Level: slog.LevelDebug}))
	clock := &stepClock{now: time.Date(2027, 1, 1, 12, 0, 0, 0, time.UTC)}
	gate := NewGate(NewClient(f.server.Client(), f.server.URL+"/auth/introspect", time.Second),
		NewCache(60*time.Second, 100, clock.Now), logger)
	if on {
		gate = gate.WithSignIn(&SignIn{
			Resource:       signInResource,
			ChallengeScope: "read",
			Exchanger:      NewExchanger(f.server.Client(), f.server.URL+"/oauth/token", serviceKey, time.Second, 100, clock.Now),
			ReadOnlyTools:  readOnlyTools,
			MaxBodyBytes:   1 << 16,
		})
	}
	down := &downstream{}
	return &signInStack{handler: auth.RequireSingleCredential(logger, gate.Wrap(down.handler())), down: down, logs: logs, clock: clock}
}

func toolCall(name string) string {
	return `{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"` + name + `","arguments":{}}}`
}

func (s *signInStack) post(token, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/mcp", strings.NewReader(body))
	req.RemoteAddr = "10.42.0.5:41234"
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	rec := httptest.NewRecorder()
	s.handler.ServeHTTP(rec, req)
	return rec
}

// challengeParams parses a WWW-Authenticate value the strict way a client
// does: one scheme, then name="value" pairs separated by commas.
func challengeParams(t *testing.T, header string) map[string]string {
	t.Helper()
	rest, ok := strings.CutPrefix(header, "Bearer ")
	if !ok {
		t.Fatalf("challenge %q is not a Bearer challenge", header)
	}
	out := map[string]string{}
	for _, part := range strings.Split(rest, ", ") {
		name, value, ok := strings.Cut(part, "=")
		if !ok || len(value) < 2 || value[0] != '"' || value[len(value)-1] != '"' || strings.ContainsAny(name, " ,") {
			t.Fatalf("challenge %q: parameter %q is not name=\"value\"", header, part)
		}
		out[name] = value[1 : len(value)-1]
	}
	return out
}

func TestSignInChallengeNamesTheDiscoveryDocument(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, true)
	rec := s.post("", toolCall("list_things"))
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("status = %d, want 401", rec.Code)
	}
	got := challengeParams(t, rec.Header().Get("WWW-Authenticate"))
	want := map[string]string{"realm": "catalyst", "scope": "read", "resource_metadata": metadataURL}
	if len(got) != len(want) {
		t.Fatalf("challenge = %v, want %v", got, want)
	}
	for k, v := range want {
		if got[k] != v {
			t.Fatalf("challenge[%s] = %q, want %q", k, got[k], v)
		}
	}
	if s.down.called != 0 || f.introspections() != 0 {
		t.Fatal("an anonymous request went past the gate")
	}
	// A refused credential says so; a missing one must not (RFC 6750 section 3).
	rec = s.post("cmcp_at_unknown_token_value", toolCall("list_things"))
	if got := challengeParams(t, rec.Header().Get("WWW-Authenticate")); rec.Code != 401 || got["error"] != "invalid_token" || got["resource_metadata"] != metadataURL {
		t.Fatalf("refused token: %d %v", rec.Code, got)
	}
}

func TestSignInTokenIsExchangedAndNeverForwarded(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, true)
	body := toolCall("change_things")
	if rec := s.post(signInToken, body); rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	// Introspection was told which server is asking.
	var sent map[string]string
	if err := json.Unmarshal([]byte(f.introspectBodies[0]), &sent); err != nil || len(sent) != 1 || sent["resource"] != signInResource {
		t.Fatalf("introspect body = %q", f.introspectBodies[0])
	}
	// The exchange was authenticated as this server and carried the token.
	form := f.exchangeForms[0]
	if f.exchangeKeys[0] != serviceKey || form.Get("grant_type") != grantTokenExchange ||
		form.Get("subject_token") != signInToken || form.Get("subject_token_type") != tokenTypeAccess || len(form) != 3 {
		t.Fatalf("exchange: key ok=%v form keys=%d", f.exchangeKeys[0] == serviceKey, len(form))
	}
	// Downstream sees the internal token and nothing of the sign-in token.
	if got := s.down.headers.Get("Authorization"); got != "Bearer "+internalToken {
		t.Fatal("the MCP handler did not receive the internal token")
	}
	if s.down.cred.Secret() != internalToken {
		t.Fatal("the credential in context is not the internal token")
	}
	for name, values := range s.down.headers {
		for _, v := range values {
			if strings.Contains(v, signInToken) {
				t.Fatalf("header %s carries the sign-in token downstream", name)
			}
		}
	}
	if s.down.body != body {
		t.Fatalf("body changed on the way through: %q", s.down.body)
	}
	if p := s.down.headers.Get(PrincipalHeader); p != "user-7" {
		t.Fatalf("principal header = %q", p)
	}
}

func TestInternalTokenIsReusedThenRenewed(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, true)
	for range 5 {
		if rec := s.post(signInToken, toolCall("list_things")); rec.Code != http.StatusOK {
			t.Fatalf("status = %d", rec.Code)
		}
	}
	if n := f.exchanges(); n != 1 {
		t.Fatalf("%d exchanges for five requests, want 1", n)
	}
	// 300 s lifetime, 60 s margin: at 239 s still reused, at 241 s renewed.
	s.clock.advance(239 * time.Second)
	s.post(signInToken, toolCall("list_things"))
	if n := f.exchanges(); n != 1 {
		t.Fatalf("renewed too early (%d exchanges)", n)
	}
	s.clock.advance(2 * time.Second)
	s.post(signInToken, toolCall("list_things"))
	if n := f.exchanges(); n != 2 {
		t.Fatalf("%d exchanges after the margin, want 2", n)
	}
}

// A revoked connection must stop within 30 seconds: the gate may not reuse an
// active answer for a sign-in token as long as it does for a key.
func TestSignInAnswerIsCachedForAtMost25Seconds(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, true)
	s.post(signInToken, toolCall("list_things"))
	s.clock.advance(24 * time.Second)
	s.post(signInToken, toolCall("list_things"))
	if n := f.introspections(); n != 1 {
		t.Fatalf("%d introspections within 25 s, want 1", n)
	}
	s.clock.advance(2 * time.Second)
	f.set(func() { delete(f.answers, signInToken) }) // revoked meanwhile
	rec := s.post(signInToken, toolCall("list_things"))
	if rec.Code != http.StatusUnauthorized || f.introspections() != 2 {
		t.Fatalf("after 26 s: status %d, %d introspections; want 401 and 2", rec.Code, f.introspections())
	}
	// The ended connection's internal token was dropped, not kept for reuse.
	f.set(func() { f.answers[signInToken] = signInAnswer("read write", signInResource) })
	before := f.exchanges()
	if rec := s.post(signInToken, toolCall("list_things")); rec.Code != http.StatusOK || f.exchanges() != before+1 {
		t.Fatalf("status %d, %d new exchanges; want a fresh exchange", rec.Code, f.exchanges()-before)
	}
	// A key keeps the configured TTL (60 s here).
	s.post(testKey, "{}")
	s.clock.advance(50 * time.Second)
	asked := f.introspections()
	s.post(testKey, "{}")
	if f.introspections() != asked {
		t.Fatal("a key's cache TTL was shortened")
	}
}

func TestTokenForAnotherServerIsRefused(t *testing.T) {
	cases := map[string]string{
		"other server":     signInAnswer("read write", "https://other.example.test/mcp"),
		"no audience":      `{"active":true,"ver":"1","token_type":"mcp_oauth","sub":"user-7","principal_type":"user","oauth_scope":"read write"}`,
		"trailing slash":   signInAnswer("read write", signInResource+"/"),
		"prefix of ours":   signInAnswer("read write", "https://mcp.example.test/mc"),
		"case differs":     signInAnswer("read write", "https://MCP.example.test/mcp"),
		"answered as key":  `{"active":true,"ver":"1","token_type":"personal_key","sub":"user-7","principal_type":"user"}`,
		"answered as jwt":  `{"active":true,"ver":"1","token_type":"jwt","sub":"user-7","principal_type":"user","aud":"` + signInResource + `"}`,
		"internal answer":  `{"active":true,"ver":"1","token_type":"mcp_internal","sub":"user-7","principal_type":"user","aud":"` + signInResource + `","oauth_scope":"read write"}`,
		"type left out":    `{"active":true,"ver":"1","sub":"user-7","principal_type":"user","aud":"` + signInResource + `","oauth_scope":"read write"}`,
		"inactive":         `{"active":false}`,
		"unknown contract": `{"active":true,"ver":"2","token_type":"mcp_oauth","sub":"user-7","principal_type":"user","aud":"` + signInResource + `","oauth_scope":"read write"}`,
	}
	for name, answer := range cases {
		t.Run(name, func(t *testing.T) {
			f := newSignInAPI(t)
			f.answers[signInToken] = answer
			s := newSignInStack(t, f, true)
			for range 2 { // the second request must not be let through by a cache
				rec := s.post(signInToken, toolCall("list_things"))
				if name == "unknown contract" {
					if rec.Code != http.StatusServiceUnavailable {
						t.Fatalf("status = %d, want 503 (fail closed)", rec.Code)
					}
				} else if rec.Code != http.StatusUnauthorized {
					t.Fatalf("status = %d, want 401", rec.Code)
				}
			}
			if s.down.called != 0 || f.exchanges() != 0 {
				t.Fatalf("handler called %d times, %d exchanges; want none", s.down.called, f.exchanges())
			}
		})
	}
}

// Only the access token may be presented. The refresh token, the internal
// token and an authorization code are members of the same family and must be
// refused even if introspection were to call them active.
func TestOtherMembersOfTheTokenFamilyAreRefused(t *testing.T) {
	for _, presented := range []string{"cmcp_rt_refresh_token_value_0001", internalToken, "cmcp_ac_authorization_code_01", "cmcp_"} {
		f := newSignInAPI(t)
		f.answers[presented] = signInAnswer("read write", signInResource)
		s := newSignInStack(t, f, true)
		if rec := s.post(presented, toolCall("list_things")); rec.Code != http.StatusUnauthorized {
			t.Fatalf("%.8s...: status = %d, want 401", presented, rec.Code)
		}
		if s.down.called != 0 || f.exchanges() != 0 {
			t.Fatalf("%.8s...: went past the gate", presented)
		}
	}
}

func TestSignInOffRefusesSignInTokensAndAsksAsBefore(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, false)
	rec := s.post(signInToken, toolCall("list_things"))
	if rec.Code != http.StatusUnauthorized || rec.Header().Get("WWW-Authenticate") != `Bearer realm="catalyst"` {
		t.Fatalf("status = %d challenge = %q", rec.Code, rec.Header().Get("WWW-Authenticate"))
	}
	if s.down.called != 0 || f.exchanges() != 0 {
		t.Fatal("a sign-in token was accepted while sign-in is off")
	}
	// The server did not name itself: the request is the one it always sent.
	if f.introspectBodies[0] != "" {
		t.Fatalf("introspect body = %q, want none", f.introspectBodies[0])
	}
	assertUnauthorized(t, s.post("", "{}"))
}

func TestKeysAreUntouchedBySignIn(t *testing.T) {
	f := newSignInAPI(t)
	s := newSignInStack(t, f, true)
	body := toolCall("change_things")
	if rec := s.post(testKey, body); rec.Code != http.StatusOK {
		t.Fatalf("status = %d", rec.Code)
	}
	if f.introspectBodies[0] != "" {
		t.Fatalf("a key was introspected with a body: %q", f.introspectBodies[0])
	}
	if f.exchanges() != 0 {
		t.Fatal("a key was exchanged")
	}
	if got := s.down.headers.Get("Authorization"); got != "Bearer "+testKey || s.down.cred.Secret() != testKey || s.down.body != body {
		t.Fatal("a key's request was changed on the way through")
	}
}

// The failure paths of introspection are the same with sign-in on, for a key
// and for a sign-in token: 503 when the API cannot answer, 429 passed through.
func TestIntrospectionFailuresAreUnchangedBySignIn(t *testing.T) {
	for _, on := range []bool{false, true} {
		for _, token := range []string{testKey, signInToken} {
			f := newSignInAPI(t)
			s := newSignInStack(t, f, on)
			f.set(func() { f.introspectStatus = http.StatusInternalServerError })
			if rec := s.post(token, "{}"); rec.Code != http.StatusServiceUnavailable || rec.Header().Get("WWW-Authenticate") != "" {
				t.Fatalf("on=%v: API failure = %d, want 503 without a challenge", on, rec.Code)
			}
			f.set(func() {
				f.introspectStatus, f.introspectHeader = http.StatusTooManyRequests, http.Header{"Retry-After": {"17"}}
			})
			if rec := s.post(token, "{}"); rec.Code != http.StatusTooManyRequests || rec.Header().Get("Retry-After") != "17" {
				t.Fatalf("on=%v: rate limit = %d Retry-After %q", on, rec.Code, rec.Header().Get("Retry-After"))
			}
			if s.down.called != 0 || f.exchanges() != 0 {
				t.Fatalf("on=%v: a request went past a failed introspection", on)
			}
		}
	}
}

func TestReadOnlyConnectionMayNotCallToolsThatChangeData(t *testing.T) {
	f := newSignInAPI(t)
	f.answers[signInToken] = signInAnswer("read", signInResource)
	f.answers[signInToken2] = signInAnswer("read write", signInResource)
	s := newSignInStack(t, f, true)

	refused := map[string]string{
		"write tool":         toolCall("change_things"),
		"unknown tool":       toolCall("no_such_tool"),
		"no tool name":       `{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{}}`,
		"name not a string":  `{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":7}}`,
		"batch hides a call": `[` + toolCall("list_things") + `,` + toolCall("change_things") + `]`,
		"leading whitespace": " \n\t" + toolCall("change_things"),
	}
	for name, body := range refused {
		rec := s.post(signInToken, body)
		if rec.Code != http.StatusForbidden {
			t.Fatalf("%s: status = %d, want 403", name, rec.Code)
		}
		got := challengeParams(t, rec.Header().Get("WWW-Authenticate"))
		if got["error"] != "insufficient_scope" || got["scope"] != "write" || got["resource_metadata"] != metadataURL {
			t.Fatalf("%s: challenge = %v", name, got)
		}
	}
	if s.down.called != 0 || f.exchanges() != 0 {
		t.Fatalf("a refused call reached the handler (%d) or was exchanged (%d)", s.down.called, f.exchanges())
	}

	allowed := map[string]string{
		"read tool":      toolCall("list_things"),
		"tools/list":     `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`,
		"initialize":     `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"name":"change_things"}}`,
		"batch of reads": `[` + toolCall("list_things") + `,{"jsonrpc":"2.0","id":2,"method":"tools/list"}]`,
		"not json":       `not json`,
	}
	for name, body := range allowed {
		before := s.down.called
		if rec := s.post(signInToken, body); rec.Code != http.StatusOK || s.down.called != before+1 {
			t.Fatalf("%s: status = %d", name, rec.Code)
		}
		if s.down.body != body {
			t.Fatalf("%s: body changed on the way through", name)
		}
	}
	// With write, the same call goes through.
	if rec := s.post(signInToken2, toolCall("change_things")); rec.Code != http.StatusOK {
		t.Fatalf("write connection: status = %d", rec.Code)
	}
}

// write includes read: a connection granted write alone can still read.
func TestWriteScopeIncludesRead(t *testing.T) {
	f := newSignInAPI(t)
	f.answers[signInToken] = signInAnswer("write", signInResource)
	s := newSignInStack(t, f, true)
	for _, tool := range []string{"list_things", "change_things"} {
		if rec := s.post(signInToken, toolCall(tool)); rec.Code != http.StatusOK {
			t.Fatalf("%s with scope write: status = %d", tool, rec.Code)
		}
	}
}

func TestConnectionWithoutReadScopeIsRefused(t *testing.T) {
	for _, scope := range []string{"", "admin", "readwrite", "READ"} {
		f := newSignInAPI(t)
		f.answers[signInToken] = signInAnswer(scope, signInResource)
		s := newSignInStack(t, f, true)
		rec := s.post(signInToken, toolCall("list_things"))
		if rec.Code != http.StatusForbidden || s.down.called != 0 {
			t.Fatalf("scope %q: status = %d", scope, rec.Code)
		}
	}
}

func TestOversizeBodyOnReadOnlyConnectionIs413(t *testing.T) {
	f := newSignInAPI(t)
	f.answers[signInToken] = signInAnswer("read", signInResource)
	s := newSignInStack(t, f, true)
	rec := s.post(signInToken, strings.Repeat(" ", 1<<16+1))
	if rec.Code != http.StatusRequestEntityTooLarge || s.down.called != 0 {
		t.Fatalf("status = %d", rec.Code)
	}
}

func TestExchangeFailures(t *testing.T) {
	cases := []struct {
		name, body string
		status     int
		header     http.Header
		want       int
	}{
		{"token no longer active", `{"error":"invalid_grant"}`, 400, nil, http.StatusUnauthorized},
		{"wrong service key", `{"error":"invalid_client"}`, 401, nil, http.StatusServiceUnavailable},
		{"not this server's token", `{"error":"invalid_target"}`, 400, nil, http.StatusServiceUnavailable},
		{"sign-in switched off", `{"error":"unsupported_grant_type"}`, 400, nil, http.StatusServiceUnavailable},
		{"api down", `oops`, 500, nil, http.StatusServiceUnavailable},
		{"rate limited", `{"error":"slow_down"}`, 429, http.Header{"Retry-After": {"7"}}, http.StatusTooManyRequests},
		{"redirect", ``, 307, http.Header{"Location": {"/redirected"}}, http.StatusServiceUnavailable},
		{"200 without a token", `{"expires_in":300}`, 200, nil, http.StatusServiceUnavailable},
		{"200 without an expiry", `{"access_token":"` + internalToken + `"}`, 200, nil, http.StatusServiceUnavailable},
		{"200 with a foreign token", `{"access_token":"eyJhbGciOi.foreign.token","expires_in":300}`, 200, nil, http.StatusServiceUnavailable},
		{"200 not json", `<html>`, 200, nil, http.StatusServiceUnavailable},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			f := newSignInAPI(t)
			f.exchangeStatus, f.exchangeBody, f.exchangeHeader = tc.status, tc.body, tc.header
			s := newSignInStack(t, f, true)
			rec := s.post(signInToken, toolCall("list_things"))
			if rec.Code != tc.want || s.down.called != 0 {
				t.Fatalf("status = %d, want %d (handler called %d)", rec.Code, tc.want, s.down.called)
			}
			if tc.want == http.StatusTooManyRequests && rec.Header().Get("Retry-After") != "7" {
				t.Fatalf("Retry-After = %q", rec.Header().Get("Retry-After"))
			}
			if tc.name == "redirect" && f.redirectHits != 0 {
				t.Fatal("the exchange followed a redirect, taking the token and the service key with it")
			}
			if misconfigured := tc.name == "wrong service key" || tc.name == "not this server's token"; misconfigured !=
				strings.Contains(s.logs.String(), "token exchange refused this server") {
				t.Fatalf("operator error log present=%v, want %v", !misconfigured, misconfigured)
			}
			if tc.want == http.StatusUnauthorized {
				// The refusal also drops the cached answer: the next request asks again.
				before := f.introspections()
				s.post(signInToken, toolCall("list_things"))
				if f.introspections() != before+1 {
					t.Fatal("a refused token's active answer stayed cached")
				}
			}
			assertNoSecrets(t, s.logs.String()+rec.Body.String()+rec.Header().Get("WWW-Authenticate"))
		})
	}
}

func assertNoSecrets(t *testing.T, text string) {
	t.Helper()
	for name, secret := range map[string]string{"sign-in token": signInToken, "internal token": internalToken,
		"service key": serviceKey, "key": testKey} {
		if strings.Contains(text, secret) {
			t.Fatalf("the %s appears in logs or a response", name)
		}
	}
}

func TestSignInLogsAndResponsesCarryNoSecrets(t *testing.T) {
	f := newSignInAPI(t)
	f.answers[signInToken2] = signInAnswer("read", signInResource)
	s := newSignInStack(t, f, true)
	var out strings.Builder
	for _, rec := range []*httptest.ResponseRecorder{
		s.post(signInToken, toolCall("change_things")),
		s.post(signInToken2, toolCall("change_things")),
		s.post("cmcp_at_unknown_token_value", toolCall("list_things")),
		s.post(internalToken, toolCall("list_things")),
		s.post("", toolCall("list_things")),
	} {
		out.WriteString(rec.Body.String())
		for k, v := range rec.Header() {
			out.WriteString(k + strings.Join(v, ""))
		}
	}
	if !strings.Contains(s.logs.String(), "insufficient_scope") {
		t.Fatalf("the refusal was not logged: %s", s.logs.String())
	}
	assertNoSecrets(t, s.logs.String()+out.String())
	if strings.Contains(s.logs.String()+out.String(), "cmcp_at_unknown_token_value") {
		t.Fatal("a refused token appears in logs or a response")
	}
}
