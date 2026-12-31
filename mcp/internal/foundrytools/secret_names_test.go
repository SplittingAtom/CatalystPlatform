package foundrytools

import (
	"encoding/json"
	"net/http"
	"slices"
	"strings"
	"testing"
)

func appWithSecrets(secrets ...any) map[string]any {
	d := createdFixture("acme-site--app", "application", "acme/site")
	d["secret_names"] = secrets
	return d
}

func TestCreateRuntimeSendsSecretNamesAndSaysWhereTheyGo(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces/acme/runtimes", []any{})
	f.reply("/runtimes", http.StatusCreated, mustJSON(t, appWithSecrets("notes-db", "Not A Name", 7)))
	res, err := call(t, mutSession(t, f), "create_runtime", map[string]any{"workspace_ref": "acme", "name": "app",
		"type": "application", "container_id": containerID, "project_ref": "site", "secret_names": []string{"notes-db"}})
	if err != nil || res.IsError {
		t.Fatalf("create_runtime: %v %s", err, resultText(res))
	}
	var body map[string]any
	reqs := f.requests()
	if err := json.Unmarshal([]byte(reqs[len(reqs)-1].Body), &body); err != nil || mustJSON(t, body["secret_names"]) != `["notes-db"]` {
		t.Fatalf("body = %v (%v)", body, err)
	}
	var out createOut
	structuredOf(t, res, &out)
	if out.Runtime["secret_namespace"] != "catalyst-ws-acme-site-dev-x7k2" || mustJSON(t, out.Runtime["secret_names"]) != `["notes-db"]` {
		t.Fatalf("runtime = %v", out.Runtime)
	}
	if !strings.Contains(resultText(res), "once these Secrets exist in namespace catalyst-ws-acme-site-dev-x7k2: notes-db") {
		t.Fatalf("text = %s", resultText(res))
	}
}

func TestSecretNamesRefusedBeforeAnythingIsSent(t *testing.T) {
	const password = "postgresql://app:hunter2@db/notes"
	for name, extra := range map[string]map[string]any{
		"a value":         {"type": "application", "secret_names": []string{password}},
		"too many":        {"type": "application", "secret_names": slices.Repeat([]string{"a"}, 11)},
		"not application": {"type": "development", "secret_names": []string{"notes-db"}},
	} {
		f := newFakeCompute(t)
		args := map[string]any{"workspace_ref": "acme", "name": "app", "container_id": containerID, "project_ref": "site"}
		for k, v := range extra {
			args[k] = v
		}
		_, err := call(t, mutSession(t, f), "create_runtime", args)
		if err == nil || strings.Contains(err.Error(), "hunter2") || len(f.requests()) != 0 {
			t.Errorf("%s: err %v, %d requests", name, err, len(f.requests()))
		}
	}
}

func TestUpdateRuntimeReplacesAndClearsSecretNames(t *testing.T) {
	for want, names := range map[string][]string{`{"secret_names":["notes-db"]}`: {"notes-db"}, `{"secret_names":[]}`: {}} {
		body, changed, err := buildUpdateBody(updateRuntimeArgs{SecretNames: names})
		if err != nil || mustJSON(t, body) != want || !slices.Equal(changed, []string{"secret_names"}) {
			t.Errorf("body = %s changed = %v err = %v, want %s", mustJSON(t, body), changed, err, want)
		}
	}
	if _, _, err := buildUpdateBody(updateRuntimeArgs{SecretNames: []string{"NOT/valid"}}); err == nil {
		t.Error("an invalid name was accepted")
	}
}

func TestOnlyApplicationsShowTheirNamespace(t *testing.T) {
	d := appWithSecrets("notes-db")
	d["type"] = "development"
	rt, ok := projectRuntime(d)
	if !ok || rt.SecretNamespace != "" || rt.SecretNames != nil {
		t.Fatalf("runtime = %+v", rt)
	}
}
