package foundrytools

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

const hostileID = "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60"

// hostileObject models contract §14 item 2 (smuggled and credential-id
// fields) plus nested and array-borne secrets and key-shaped values.
func hostileObject() map[string]any {
	return map[string]any{
		"id": hostileID, "name": "site", "status": "ready", "project_ref": "acme/site",
		"access_token_enc": "gAAAAB-enc", "project_git_token": "ghp_smuggled", "model_pull_token": "x",
		"lake_key_id": "k1", "model_key_id": "k2", "serving_token_id": "k3", "headless_service_account_id": "k4",
		"injected_env":  []any{map[string]any{"name": "A", "value": "hunter2"}},
		"injected":      true,
		"ssh_nodeport":  30422,
		"SSH_Host_Key":  "ssh-ed25519 AAAA",
		"open_url":      "https://x.example/?token=abc",
		"url":           "https://x.example/",
		"Authorization": "Bearer abc",
		"Cookie":        "sb-access-token=abc",
		"db_password":   "pw",
		"nested": map[string]any{
			"api_key":     "x",
			"credentials": map[string]any{"user": "u"},
			"inner": []any{
				map[string]any{"client_secret": "x", "ok": "keep"},
				map[string]any{"aws_access_key_id": "x", "ok2": "keep"},
			},
		},
		"values": []any{"keep", "pk_live_abc", "sk_live_def", "Bearer abc", "eyJhbGciOiJIUzI1NiJ9.e30.sig", " bearer lower"},
		"note":   "pk_live_shouldgo",
		"jwt":    "eyJhbGciOiJIUzI1NiJ9.e30.sig",
	}
}

func deepCopy(t *testing.T, v any) any {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	var out any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestStripRemovesEverySensitiveKeyAndKeyShapedValue(t *testing.T) {
	in := hostileObject()
	before := deepCopy(t, in)
	out := Strip(in)
	raw, _ := json.Marshal(out)
	text := string(raw)
	for _, banned := range []string{
		"access_token_enc", "project_git_token", "model_pull_token", "lake_key_id", "model_key_id", "serving_token_id",
		"headless_service_account_id", "injected", "hunter2", "ssh", "SSH", "open_url", `"url"`, "Authorization",
		"Cookie", "password", "api_key", "credentials", "client_secret", "access_key", "pk_live_", "sk_live_",
		"Bearer", "bearer", "eyJ",
	} {
		if strings.Contains(text, banned) {
			t.Errorf("Strip output still contains %q: %s", banned, text)
		}
	}
	if got := strings.Count(text, `"keep"`); got != 3 {
		t.Errorf("legitimate values lost (%d of 3 keep): %s", got, text)
	}
	m := out.(map[string]any)
	for _, k := range []string{"id", "name", "status", "project_ref"} {
		if m[k] != in[k] {
			t.Errorf("Strip ate legitimate field %s: %v", k, m[k])
		}
	}
	if !reflect.DeepEqual(deepCopy(t, in), before) {
		t.Fatal("Strip mutated its input")
	}
}

func TestStripKeepsLegitimateFields(t *testing.T) {
	in := map[string]any{"id": hostileID, "name": "n", "status": "ready", "project_ref": "acme/site",
		"type": "agent", "health": "ok", "restart_count": 2.0, "crash_reason": "OOMKilled", "slug": "acme-x",
		"created_at": "2026-10-20T14:03:11Z", "ready": true, "exit_code": nil}
	out := Strip(in).(map[string]any)
	if !reflect.DeepEqual(out, in) {
		t.Fatalf("Strip changed a clean object:\n got %v\nwant %v", out, in)
	}
}

func TestAllowProjectsOnlyListedFields(t *testing.T) {
	in := hostileObject()
	out := Allow(in, []string{"id", "name", "status", "project_ref", "missing"})
	want := map[string]any{"id": hostileID, "name": "site", "status": "ready", "project_ref": "acme/site"}
	if !reflect.DeepEqual(out, want) {
		t.Fatalf("Allow = %v, want %v", out, want)
	}
	out["id"] = "changed"
	if in["id"] != hostileID {
		t.Fatal("Allow result aliases its input")
	}
	if Allow(nil, []string{"id"}) == nil {
		t.Fatal("Allow(nil) must be an empty map, not nil")
	}
}

func TestScrubTextRedactsInlineSecrets(t *testing.T) {
	in := "clone https://oauth2:abcd1234@git.example/acme/site.git failed; key pk_live_AbC_123 and sk_live_x-y " +
		"header Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln and token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln " +
		"env API_KEY=supersecret DB_PASSWORD=pw ok=fine"
	out := ScrubText(in)
	for _, banned := range []string{"abcd1234", "pk_live_AbC", "sk_live_x", "eyJ", "supersecret", "=pw"} {
		if strings.Contains(out, banned) {
			t.Errorf("ScrubText left %q in %q", banned, out)
		}
	}
	for _, kept := range []string{"https://[REDACTED]@git.example/acme/site.git", "ok=fine", "API_KEY=[REDACTED]"} {
		if !strings.Contains(out, kept) {
			t.Errorf("ScrubText output %q lacks %q", out, kept)
		}
	}
}

func TestCleanLineStripsControlsAndTruncates(t *testing.T) {
	if got := cleanLine("a\x1b[31mred\x1b[0m\nb\x00c", 100); got != "ared bc" {
		t.Fatalf("cleanLine = %q", got)
	}
	if got := cleanLine(strings.Repeat("é", 10), 4); got != "éééé…" {
		t.Fatalf("truncate = %q", got)
	}
}

func TestCleanBlockKeepsTailWithinByteCap(t *testing.T) {
	in := strings.Repeat("line\n", 100) + "LAST pk_live_zzz\x1b[0m"
	out, truncated := cleanBlock(in, 64)
	if !truncated || len(out) > 64 || !strings.HasSuffix(out, "LAST [REDACTED]") {
		t.Fatalf("cleanBlock = %q truncated=%v", out, truncated)
	}
	if out, truncated := cleanBlock("short\tok\n", 64); truncated || out != "short\tok\n" {
		t.Fatalf("cleanBlock short = %q %v", out, truncated)
	}
}

func TestScrubTextCoversCommonSecretShapes(t *testing.T) {
	pem := "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7\nline2secret\n-----END RSA PRIVATE KEY-----"
	cases := []struct{ name, in, secret string }{
		{"api_key colon", "config api_key: s3cr3tvalue here", "s3cr3tvalue"},
		{"password equals mixed case", "PassWord=hunter22 next", "hunter22"},
		{"passwd", "passwd = pw-9988", "pw-9988"},
		{"secret", "client secret: abc999xyz", "abc999xyz"},
		{"token", "token=tok123456", "tok123456"},
		{"access-key", "access-key: AKX-77-secret", "AKX-77-secret"},
		{"private_key", "private_key=pkvalue123", "pkvalue123"},
		{"json form", `{"api_key": "json-secret-1", "other": "fine"}`, "json-secret-1"},
		{"json quoted with space", `{"password":"two words"}`, "words"},
		{"cli form", "run --password cli-secret-2 --verbose", "cli-secret-2"},
		{"cli equals", "run --token=cli-secret-3", "cli-secret-3"},
		{"x-api-key header", "X-Api-Key: hdr-secret-4", "hdr-secret-4"},
		{"basic auth header", "Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"},
		{"github pat", "pushed with ghp_AbCdEf123456 ok", "ghp_AbCdEf123456"},
		{"github oauth", "gho_Zz99Yy88 used", "gho_Zz99Yy88"},
		{"gitlab pat", "glpat-abcDEF_123-xyz rejected", "glpat-abcDEF_123-xyz"},
		{"aws key id", "key AKIAIOSFODNN7EXAMPLE denied", "AKIAIOSFODNN7EXAMPLE"},
		{"slack bot", "xoxb-1234-5678-abcdef sent", "xoxb-1234-5678-abcdef"},
		{"slack user", "xoxp-1234-abcdef sent", "xoxp-1234-abcdef"},
		{"pem", "before\n" + pem + "\nafter", "line2secret"},
		{"pem unterminated", "log tail -----BEGIN PRIVATE KEY-----\nMIIEvAIBADAN", "MIIEvAIBADAN"},
		{"url slash password", "clone https://bob:pa/ss%2Fw+rd@git.example/x.git", "pa/ss%2Fw+rd"},
		{"url plain password", "redis://user:pw123@cache:6379", "pw123"},
		{"python dict password", "Provisioning failed: {'user': 'bob', 'password': 'hunter2'}", "hunter2"},
		{"python dict api_key", "Provisioning failed: {'api_key': 'zz-secret-77', 'n': 1}", "zz-secret-77"},
		{"python dict spaced", "{'token' : 'two words'}", "words"},
		{"single-quoted key equals", "'secret'=plainval9", "plainval9"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			out := ScrubText(tc.in)
			if strings.Contains(out, tc.secret) {
				t.Fatalf("ScrubText left %q in %q", tc.secret, out)
			}
			if !strings.Contains(out, "[REDACTED") {
				t.Fatalf("no redaction marker in %q", out)
			}
			if again := ScrubText(out); again != out {
				t.Errorf("not idempotent: %q -> %q", out, again)
			}
		})
	}
	if out := ScrubText("a\n" + pem + "\nb"); !strings.Contains(out, "[REDACTED PEM]") || !strings.HasPrefix(out, "a\n") || !strings.HasSuffix(out, "\nb") {
		t.Errorf("PEM not collapsed to [REDACTED PEM]: %q", out)
	}
	if out := ScrubText(`{'other': 'fine', 'password': 'x'}`); !strings.Contains(out, `'other': 'fine'`) ||
		!strings.Contains(out, `'password': '[REDACTED]'`) {
		t.Errorf("Python dict not scrubbed in place: %q", out)
	}
	if out := ScrubText(`{"other": "fine", "api_key": "x"}`); !strings.Contains(out, `"other": "fine"`) {
		t.Errorf("neighbouring JSON damaged: %q", out)
	}
}

func TestScrubTextLeavesOrdinaryTextAlone(t *testing.T) {
	for _, s := range []string{
		"Container exited with code 137 (OOMKilled)",
		"authorization failed for user", "basic configuration loaded in 12ms",
		"clone https://git.example/acme/site.git/info/refs failed",
		"tokens used: 5", "the secret garden", "pulling image registry:5000/catalyst/api@sha256:abcd",
		"listening on host:8080 and ok=fine", "see -----BEGIN CERTIFICATE----- marker",
		"keyboard shortcuts for api keys", "AKIA short",
	} {
		if out := ScrubText(s); out != s {
			t.Errorf("ordinary text changed:\n in %q\nout %q", s, out)
		}
	}
}

func TestScrubTextKeepsExistingRules(t *testing.T) {
	out := ScrubText("pk_live_abc sk_live_def eyJhbGciOiJIUzI1NiJ9.e30.sig Bearer abc.def")
	if strings.Contains(out, "live_") || strings.Contains(out, "eyJ") || strings.Contains(out, "abc.def") {
		t.Fatalf("existing rules regressed: %q", out)
	}
}

func TestStripNormalisesKeyAndDropsNewNames(t *testing.T) {
	in := map[string]any{
		"X-Api-Key": "v", "Set-Cookie": "v", "Proxy-Authorization": "v", "set_cookie": "v", "x_api_key": "v",
		"Client-Secret": "v", "access-key-id": "v", "Private-Key": "v", "Service-Account": "v",
		"owner_id": ownerUUID, "namespace": "catalyst-ws-x", "ingress_host": "h", "workspace_url": "u", "app_command": "c",
		"OWNER_ID": "x", "Ingress-Host": "x", "Workspace-URL": "x", "App-Command": "x",
		"keep": "yes",
	}
	out := Strip(in).(map[string]any)
	if len(out) != 1 || out["keep"] != "yes" {
		t.Fatalf("Strip left sensitive keys: %v", out)
	}
}

func TestStripDoesNotEatLegitimateKeys(t *testing.T) {
	in := map[string]any{
		"id": hostileID, "name": "n", "status": "ready", "project_ref": "acme/site", "workspace_ref": "acme",
		"tokens": map[string]any{"prompt": 12.0, "completion": 3.0},
	}
	out := Strip(in).(map[string]any)
	if !reflect.DeepEqual(out, in) {
		t.Fatalf("Strip changed legitimate keys:\n got %v\nwant %v", out, in)
	}
	if got := Strip(map[string]any{"tokens": "abc123"}).(map[string]any); len(got) != 0 {
		t.Errorf("a string under tokens must still be stripped: %v", got)
	}
	if got := Strip(map[string]any{"tokens": []any{"abc"}}).(map[string]any); len(got) != 0 {
		t.Errorf("a list under tokens must still be stripped: %v", got)
	}
}

func TestCleanDropsUnicodeFormatCharactersBeforeScrubbing(t *testing.T) {
	hidden := []string{"\u200b", "\u200d", "\u2060", "\ufeff", "\u202e", "\u2066", "\U000e0041"}
	for _, h := range hidden {
		in := "key sk_live_" + h + "abc and" + h + "ok"
		if got := cleanLine(in, 100); got != "key [REDACTED] andok" {
			t.Errorf("cleanLine(%U) = %q", []rune(h)[0], got)
		}
		got, _ := cleanBlock(in+"\n", 100)
		if got != "key [REDACTED] andok\n" {
			t.Errorf("cleanBlock(%U) = %q", []rune(h)[0], got)
		}
	}
	// A secret split by a zero-width character in the middle of the prefix.
	if got := cleanLine("sk_\u200blive_abc", 100); got != "[REDACTED]" {
		t.Errorf("split prefix = %q", got)
	}
}
