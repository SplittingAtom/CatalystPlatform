package foundrytools

import (
	"net/http"
	"strings"
	"testing"
)

const testAppsDomain = "app.foundry.example"

func appFixture(status, subdomain, tier string) map[string]any {
	d := detailFixture(idA, "acme/circle")
	d["type"], d["status"], d["subdomain"], d["access_tier"], d["name"] = "application", status, subdomain, tier, "acme-circle--app"
	return d
}

type appURLOut struct {
	URL      string `json:"url"`
	Ready    bool   `json:"ready"`
	Verified bool   `json:"verified"`
	Access   string `json:"access"`
	Status   string `json:"status"`
}

func runAppURL(t *testing.T, fixture map[string]any, openURL func(*fakeCompute)) (appURLOut, []upstreamCall, string, bool) {
	t.Helper()
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces/acme/runtimes/"+idA, fixture)
	if openURL != nil {
		openURL(f)
	}
	cs := sessionWith(t, f, Deps{LogTailLines: 500, LogMaxBytes: 1 << 18, AppsBaseDomain: testAppsDomain})
	res, err := call(t, cs, "get_app_url", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil {
		t.Fatalf("call: %v", err)
	}
	var out appURLOut
	if !res.IsError {
		structuredOf(t, res, &out)
	}
	return out, f.requests(), resultText(res), res.IsError
}

func TestGetAppURLReadyIsConfirmedAndStripped(t *testing.T) {
	out, reqs, text, isErr := runAppURL(t, appFixture("ready", "circle", "workspace"), func(f *fakeCompute) {
		f.replyJSON(t, "/runtimes/"+idA+"/open-url", map[string]any{"url": "https://user:pw@circle.app.foundry.example/x?token=secret#f"})
	})
	if isErr {
		t.Fatalf("unexpected error: %s", text)
	}
	if out.URL != "https://circle.app.foundry.example" || !out.Ready || !out.Verified {
		t.Fatalf("out = %+v", out)
	}
	if strings.Contains(text, "secret") || strings.Contains(text, "user:pw") {
		t.Fatalf("credential leaked: %s", text)
	}
	if len(reqs) != 2 || reqs[1].Method != http.MethodGet || reqs[1].Path != "/runtimes/"+idA+"/open-url" {
		t.Fatalf("upstream = %+v", reqs)
	}
	if !strings.Contains(out.Access, "members of workspace acme") {
		t.Fatalf("access = %q", out.Access)
	}
}

func TestGetAppURLNotReadyIsBuiltLocally(t *testing.T) {
	out, reqs, text, isErr := runAppURL(t, appFixture("provisioning", "circle", "public"), nil)
	if isErr {
		t.Fatalf("unexpected error: %s", text)
	}
	if out.URL != "https://circle.app.foundry.example" || out.Ready || out.Verified || out.Status != "provisioning" {
		t.Fatalf("out = %+v", out)
	}
	if len(reqs) != 1 {
		t.Fatalf("only the gate GET expected, got %+v", reqs)
	}
	if !strings.Contains(text, "once it is ready") || !strings.Contains(out.Access, "anyone on the internet") {
		t.Fatalf("text = %s access = %s", text, out.Access)
	}
}

func TestGetAppURLComputeRefusalKeepsLocalURL(t *testing.T) {
	out, _, _, isErr := runAppURL(t, appFixture("ready", "circle", "workspace"), func(f *fakeCompute) {
		f.reply("/runtimes/"+idA+"/open-url", http.StatusConflict, `{"detail":"Workspace has no ingress URL"}`)
	})
	if isErr || out.URL != "https://circle.app.foundry.example" || out.Verified {
		t.Fatalf("out = %+v err=%v", out, isErr)
	}
}

func TestGetAppURLRefusesDevelopmentRuntimes(t *testing.T) {
	_, reqs, text, isErr := runAppURL(t, detailFixture(idA, "acme/site"), nil)
	if !isErr || !strings.Contains(text, "only application Runtimes") {
		t.Fatalf("want refusal, got err=%v %s", isErr, text)
	}
	if len(reqs) != 1 {
		t.Fatalf("nothing beyond the gate should be sent: %+v", reqs)
	}
}

func TestGetAppURLWithoutSubdomainIsRefused(t *testing.T) {
	_, _, text, isErr := runAppURL(t, appFixture("pending", "", "workspace"), nil)
	if !isErr || !strings.Contains(text, "no subdomain") {
		t.Fatalf("want refusal, got err=%v %s", isErr, text)
	}
}

func TestGetAppURLHidesAgentRuntimes(t *testing.T) {
	fx := appFixture("ready", "circle", "workspace")
	fx["type"] = "agent"
	_, _, text, isErr := runAppURL(t, fx, nil)
	if !isErr || !strings.Contains(text, runtimeNotFoundDetail) {
		t.Fatalf("want not found, got err=%v %s", isErr, text)
	}
}

func TestHostOnlyURL(t *testing.T) {
	for raw, want := range map[string]string{
		"https://a.b.example/path?token=x#f": "https://a.b.example",
		"https://u:p@a.b.example":            "https://a.b.example",
		"http://a.b.example":                 "",
		"not a url":                          "",
		"":                                   "",
	} {
		if got := hostOnlyURL(raw); got != want {
			t.Errorf("hostOnlyURL(%q) = %q, want %q", raw, got, want)
		}
	}
}

func TestListAndGetRuntimeCarryTheAppURL(t *testing.T) {
	f := newFakeCompute(t)
	app := appFixture("ready", "circle", "workspace")
	dev := detailFixture(idB, "acme/site")
	f.replyJSON(t, "/foundry/workspaces/acme/runtimes", []any{app, dev})
	f.replyJSON(t, "/foundry/workspaces/acme/runtimes/"+idA, app)
	cs := sessionWith(t, f, Deps{LogTailLines: 500, LogMaxBytes: 1 << 18, AppsBaseDomain: testAppsDomain})
	res, err := call(t, cs, "list_runtimes", map[string]any{"workspace_ref": "acme"})
	if err != nil || res.IsError {
		t.Fatalf("list_runtimes: %v %s", err, resultText(res))
	}
	var list struct {
		Runtimes []map[string]any `json:"runtimes"`
	}
	structuredOf(t, res, &list)
	urls := map[string]any{}
	for _, r := range list.Runtimes {
		urls[r["id"].(string)] = r["url"]
	}
	if urls[idA] != "https://circle.app.foundry.example" || urls[idB] != nil {
		t.Fatalf("urls = %v", urls)
	}
	res, err = call(t, cs, "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || res.IsError {
		t.Fatalf("get_runtime: %v %s", err, resultText(res))
	}
	var one struct {
		Runtime map[string]any `json:"runtime"`
	}
	structuredOf(t, res, &one)
	if one.Runtime["url"] != "https://circle.app.foundry.example" {
		t.Fatalf("get_runtime url = %v", one.Runtime["url"])
	}
}
