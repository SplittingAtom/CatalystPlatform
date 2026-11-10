package tools

import (
	"encoding/json"
	"strings"
	"testing"
)

const (
	storageStatusBody  = `{"multi_bucket_enabled":true,"bucket_count":3,"default_bucket":"catalyst","tier_coverage":{"bronze":true,"silver":true,"gold":true,"sandbox":false,"bad key":true}}`
	storageBucketsBody = `{"buckets":[
	  {"id":"0b3ff2e4-6d3a-4c3e-9a6b-1f2e3d4c5b6a","name":"Gold","bucket_name":"catalyst","endpoint":"http://192.168.1.5:9000","region":"us-east-1","tiers":["gold"],"priority":100,"warehouse_prefix":"warehouse","description":"Business-ready","metadata":{"owner":"ops"},"status":"active","is_default":true,"category":"iceberg","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z","has_custom_credentials":false,"access_key_id":"AKIA-LEAK","secret_access_key":"s3cr3t-LEAK"},
	  {"id":"1b3ff2e4-6d3a-4c3e-9a6b-1f2e3d4c5b6a","name":"Bronze\u0007","bucket_name":"catalystbronze","endpoint":"http://192.168.1.5:9000","tiers":["bronze","Silver",7],"priority":-5,"status":"disabled","is_default":"yes","category":"ICEBERG","has_custom_credentials":true},
	  {"id":"not-a-uuid","name":"Ghost","bucket_name":"ghost","endpoint":"http://minio:9000"},
	  {"id":"2b3ff2e4-6d3a-4c3e-9a6b-1f2e3d4c5b6a","name":"","bucket_name":"nameless","endpoint":"http://minio:9000"},
	  {"id":"3b3ff2e4-6d3a-4c3e-9a6b-1f2e3d4c5b6a","name":"Leaky","bucket_name":"leaky","endpoint":"http://AKIA-LEAK:s3cr3t-LEAK@minio:9000/x?y=1"},
	  {"id":"4b3ff2e4-6d3a-4c3e-9a6b-1f2e3d4c5b6a","name":"Pathy","bucket_name":"pathy","endpoint":"https://minio.example:9000/path/?q=1#f","priority":7}
	],"total":6}`
)

func storageAPI(t *testing.T) *stubAPI {
	t.Helper()
	api := newStubAPI(t)
	api.route("/storage/status", 200, storageStatusBody)
	api.route("/storage/buckets", 200, storageBucketsBody)
	return api
}

type storageOut struct {
	BucketCount     int              `json:"bucket_count"`
	DefaultBucket   string           `json:"default_bucket"`
	TierCoverage    map[string]bool  `json:"tier_coverage"`
	Buckets         []map[string]any `json:"buckets"`
	Count           int              `json:"count"`
	IncludeDisabled bool             `json:"include_disabled"`
}

// CAT-248: both storage tools read status + buckets, project an allow-list
// (never a credential), validate what they pass on and summarize counts.
func TestStorageToolsProjectBucketsAndNeverCredentials(t *testing.T) {
	for _, name := range []string{"list_storage_buckets", "open_storage"} {
		t.Run(name, func(t *testing.T) {
			api := storageAPI(t)
			res, err := call(t, session(t, api), name, map[string]any{})
			if err != nil || res.IsError {
				t.Fatalf("%s: %v %+v", name, err, res)
			}
			var out storageOut
			if err := json.Unmarshal([]byte(structuredJSON(t, res)), &out); err != nil {
				t.Fatal(err)
			}
			if out.BucketCount != 3 || out.DefaultBucket != "catalyst" || out.Count != 3 || out.IncludeDisabled {
				t.Fatalf("out = %+v", out)
			}
			if _, bad := out.TierCoverage["bad key"]; bad || !out.TierCoverage["gold"] || out.TierCoverage["sandbox"] {
				t.Errorf("tier_coverage = %v", out.TierCoverage)
			}
			gold := out.Buckets[0]
			if gold["name"] != "Gold" || gold["bucket_name"] != "catalyst" || gold["is_default"] != true || gold["category"] != "iceberg" ||
				gold["priority"] != 100.0 || gold["status"] != "active" || gold["has_custom_credentials"] != false {
				t.Errorf("gold = %v", gold)
			}
			for _, leak := range []string{"access_key_id", "secret_access_key", "metadata", "created_at"} {
				if _, ok := gold[leak]; ok {
					t.Errorf("%s projected", leak)
				}
			}
			bronze := out.Buckets[1]
			if _, present := bronze["category"]; bronze["name"] != "Bronze" || bronze["priority"] != 0.0 || bronze["is_default"] != false || present {
				t.Errorf("bronze = %v", bronze)
			}
			if tiers, _ := bronze["tiers"].([]any); len(tiers) != 1 || tiers[0] != "bronze" {
				t.Errorf("bronze tiers = %v", bronze["tiers"])
			}
			pathy := out.Buckets[2]
			if pathy["name"] != "Pathy" || pathy["endpoint"] != "https://minio.example:9000" {
				t.Errorf("pathy = %v (endpoint must be scheme and host only)", pathy)
			}
			raw := structuredJSON(t, res) + resultText(res)
			if strings.Contains(raw, "LEAK") {
				t.Fatalf("credential leaked: %s", raw)
			}
			text := resultText(res)
			if strings.Contains(text, "catalyst") {
				t.Errorf("bucket name in the text summary: %s", text)
			}
			if !strings.Contains(text, "3 buckets") || !strings.Contains(text, "a default bucket is set") ||
				!strings.Contains(text, "tiers covered: bronze, gold, silver") || !strings.Contains(text, "not covered: sandbox") {
				t.Errorf("summary = %s", text)
			}
			if (name == "open_storage") != strings.Contains(text, "Catalyst Storage") {
				t.Errorf("app hint = %s", text)
			}
			if api.count() != 2 || api.calls("/storage/status") != 1 || api.calls("/storage/buckets") != 1 {
				t.Errorf("upstream calls = %d", api.count())
			}
			if last := api.last(t); last.Query != "include_disabled=false" {
				t.Errorf("buckets query = %q", last.Query)
			}
		})
	}
}

func TestStorageIncludeDisabledIsPassedUpstream(t *testing.T) {
	api := storageAPI(t)
	res, err := call(t, session(t, api), "open_storage", map[string]any{"include_disabled": true})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	var out storageOut
	if err := json.Unmarshal([]byte(structuredJSON(t, res)), &out); err != nil {
		t.Fatal(err)
	}
	if !out.IncludeDisabled {
		t.Errorf("out = %+v", out)
	}
	if last := api.last(t); last.Query != "include_disabled=true" {
		t.Errorf("buckets query = %q", last.Query)
	}
	if !strings.Contains(resultText(res), "disabled included") {
		t.Errorf("summary = %s", resultText(res))
	}
}

func TestStorageUpstreamFailuresAreToolErrors(t *testing.T) {
	for _, tc := range []struct{ path, body string }{
		{"/storage/status", `{"detail":"Storage system unavailable"}`},
		{"/storage/buckets", `{"detail":"forbidden"}`},
	} {
		api := storageAPI(t)
		api.route(tc.path, 503, tc.body)
		res, err := call(t, session(t, api), "list_storage_buckets", nil)
		if err != nil || !res.IsError {
			t.Fatalf("%s: %v %+v", tc.path, err, res)
		}
		if res.StructuredContent != nil {
			t.Errorf("%s: isError result carries structuredContent", tc.path)
		}
	}
	api := storageAPI(t)
	api.route("/storage/buckets", 200, `not json`)
	res, err := call(t, session(t, api), "list_storage_buckets", nil)
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected") {
		t.Fatalf("garbage body: %v %+v", err, res)
	}
}
