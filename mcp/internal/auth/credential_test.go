package auth

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

const (
	serviceKey  = "sk_live_service_secret_value"
	personalKey = "pk_live_personal_secret_value"
	jwt         = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1In0.c2lnbmF0dXJl"
)

func TestFromHeader(t *testing.T) {
	cases := []struct {
		name       string
		headers    map[string][]string
		wantOK     bool
		wantErr    error
		wantKind   Kind
		wantHeader string // normalized forwarded header name
		wantValue  string // normalized forwarded header value
	}{
		{name: "key only", headers: map[string][]string{"X-Api-Key": {personalKey}},
			wantOK: true, wantKind: KindAPIKey, wantHeader: "X-API-Key", wantValue: personalKey},
		{name: "bearer service key", headers: map[string][]string{"Authorization": {"Bearer " + serviceKey}},
			wantOK: true, wantKind: KindAPIKey, wantHeader: "X-API-Key", wantValue: serviceKey},
		{name: "bearer personal key, lower-case scheme", headers: map[string][]string{"Authorization": {"bearer " + personalKey}},
			wantOK: true, wantKind: KindAPIKey, wantHeader: "X-API-Key", wantValue: personalKey},
		{name: "bearer jwt", headers: map[string][]string{"Authorization": {"Bearer " + jwt}},
			wantOK: true, wantKind: KindBearer, wantHeader: "Authorization", wantValue: "Bearer " + jwt},
		{name: "jwt in x-api-key is forwarded as bearer", headers: map[string][]string{"X-Api-Key": {jwt}},
			wantOK: true, wantKind: KindBearer, wantHeader: "Authorization", wantValue: "Bearer " + jwt},
		{name: "both same value", headers: map[string][]string{"X-Api-Key": {serviceKey}, "Authorization": {"Bearer " + serviceKey}},
			wantOK: true, wantKind: KindAPIKey, wantHeader: "X-API-Key", wantValue: serviceKey},
		{name: "both different", headers: map[string][]string{"X-Api-Key": {serviceKey}, "Authorization": {"Bearer " + jwt}},
			wantErr: ErrTwoCredentials},
		{name: "two x-api-key values", headers: map[string][]string{"X-Api-Key": {serviceKey, personalKey}},
			wantErr: ErrTwoCredentials},
		{name: "neither", headers: map[string][]string{}},
		{name: "basic scheme", headers: map[string][]string{"Authorization": {"Basic dXNlcjpwYXNz"}},
			wantErr: ErrMalformedCredential},
		{name: "empty bearer", headers: map[string][]string{"Authorization": {"Bearer   "}},
			wantErr: ErrMalformedCredential},
		{name: "empty key", headers: map[string][]string{"X-Api-Key": {"  "}},
			wantErr: ErrMalformedCredential},
		{name: "control characters", headers: map[string][]string{"X-Api-Key": {"pk_live_a\r\nX-Evil: 1"}},
			wantErr: ErrMalformedCredential},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			h := http.Header(tc.headers)
			cred, ok, err := FromHeader(h)
			if !errors.Is(err, tc.wantErr) {
				t.Fatalf("err = %v, want %v", err, tc.wantErr)
			}
			if err != nil {
				return
			}
			if ok != tc.wantOK {
				t.Fatalf("ok = %v, want %v", ok, tc.wantOK)
			}
			if !ok {
				return
			}
			if cred.Kind() != tc.wantKind {
				t.Errorf("kind = %v, want %v", cred.Kind(), tc.wantKind)
			}
			out := http.Header{}
			cred.Apply(out)
			if len(out) != 1 {
				t.Fatalf("Apply set %d headers, want exactly one: %v", len(out), out)
			}
			if got := out.Get(tc.wantHeader); got != tc.wantValue {
				t.Errorf("forwarded %s = %q, want %q", tc.wantHeader, got, tc.wantValue)
			}
		})
	}
}

func TestCredentialNeverFormatsItsValue(t *testing.T) {
	cred, ok, err := FromHeader(http.Header{"X-Api-Key": {personalKey}})
	if err != nil || !ok {
		t.Fatalf("FromHeader: %v %v", ok, err)
	}
	var buf bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&buf, nil))
	logger.Info("credential", "cred", cred, "ptr", &cred)
	fmt.Fprintf(&buf, "%v %+v %#v %s %q", cred, cred, cred, cred, cred)
	if strings.Contains(buf.String(), "secret_value") {
		t.Fatalf("credential value leaked: %s", buf.String())
	}
}

func TestMiddleware(t *testing.T) {
	var logBuf bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logBuf, &slog.HandlerOptions{Level: slog.LevelDebug}))

	var seen Credential
	var seenOK bool
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen, seenOK = FromContext(r.Context())
		w.WriteHeader(http.StatusNoContent)
	})
	h := RequireSingleCredential(logger, next)

	serve := func(headers map[string]string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "/mcp", nil)
		for k, v := range headers {
			req.Header.Set(k, v)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}

	rec := serve(map[string]string{"X-API-Key": serviceKey, "Authorization": "Bearer " + jwt})
	if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), "two credentials supplied") {
		t.Fatalf("two credentials = %d %q, want 400 two credentials supplied", rec.Code, rec.Body.String())
	}

	rec = serve(map[string]string{"Authorization": "Basic Zm9vOmJhcg=="})
	if rec.Code != http.StatusBadRequest {
		t.Fatalf("malformed = %d, want 400", rec.Code)
	}

	rec = serve(nil)
	if rec.Code != http.StatusNoContent || seenOK {
		t.Fatalf("no credential = %d (ok=%v), want pass-through without credential", rec.Code, seenOK)
	}

	rec = serve(map[string]string{"Authorization": "Bearer " + personalKey})
	if rec.Code != http.StatusNoContent || !seenOK || seen.Kind() != KindAPIKey {
		t.Fatalf("bearer key = %d ok=%v kind=%v", rec.Code, seenOK, seen.Kind())
	}

	for _, secret := range []string{serviceKey, personalKey, jwt, "Zm9vOmJhcg=="} {
		if strings.Contains(logBuf.String(), secret) {
			t.Fatalf("log contains a credential: %s", logBuf.String())
		}
	}
}
