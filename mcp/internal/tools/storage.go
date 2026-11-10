package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Storage tools (CAT-248): the lake's S3 bucket registry as the Catalyst
// Storage MCP App renders it. Both tools proxy GET /storage/status and
// GET /storage/buckets with the caller's credential; credentials of a bucket
// are never read (the REST API masks them, and the projection below is an
// allow-list).

// descListStorageBuckets and descOpenStorage are spec-owned (CAT-248).
const descListStorageBuckets = "List the lake's storage buckets and the storage status.\n\n" +
	"Returns bucket_count, the default bucket, tier_coverage (which quality tiers, bronze, silver, gold and sandbox, " +
	"have a bucket) and every bucket's id, name, S3 bucket name, endpoint, region, tiers, routing priority, warehouse " +
	"prefix, status, category (iceberg, logs or unstructured), whether it is the default and whether it carries its " +
	"own credentials. Credentials are never returned. include_disabled also lists disabled buckets."

const descOpenStorage = "Open Catalyst Storage, a dashboard of the lake's S3 buckets: tier coverage, the default bucket " +
	"and each bucket's tiers, routing and status, with details per bucket. include_disabled is optional. Hosts that " +
	"render MCP Apps show the dashboard; others receive the same bucket list as list_storage_buckets."

// Caps on what a bucket row may carry.
const (
	maxListedBuckets   = 200
	maxBucketTextRunes = 255
	maxBucketDescRunes = 1000
	maxBucketTiers     = 8
)

var (
	bucketUUIDPattern  = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	bucketTokenPattern = regexp.MustCompile(`^[a-z_]{1,32}$`)
)

type storageArgs struct {
	IncludeDisabled bool `json:"include_disabled,omitempty" jsonschema:"also list disabled buckets (default false)"`
}

// StorageBucket is the allow-listed projection of one bucket.
type StorageBucket struct {
	ID                   string   `json:"id"`
	Name                 string   `json:"name" jsonschema:"the bucket's display name"`
	BucketName           string   `json:"bucket_name" jsonschema:"the S3 bucket name"`
	Endpoint             string   `json:"endpoint" jsonschema:"the S3 endpoint URL"`
	Region               string   `json:"region,omitempty"`
	Tiers                []string `json:"tiers" jsonschema:"quality tiers routed to this bucket: bronze, silver, gold, sandbox"`
	Priority             int64    `json:"priority" jsonschema:"routing priority, lower wins"`
	WarehousePrefix      string   `json:"warehouse_prefix,omitempty"`
	Status               string   `json:"status,omitempty" jsonschema:"active, readonly, disabled or archive"`
	IsDefault            bool     `json:"is_default"`
	Category             string   `json:"category,omitempty" jsonschema:"iceberg, logs or unstructured"`
	HasCustomCredentials bool     `json:"has_custom_credentials"`
	Description          string   `json:"description,omitempty"`
}

// StorageOutput is list_storage_buckets' and open_storage's structuredContent.
type StorageOutput struct {
	BucketCount     int             `json:"bucket_count" jsonschema:"active buckets, from the storage status"`
	DefaultBucket   string          `json:"default_bucket,omitempty" jsonschema:"S3 bucket name of the default bucket"`
	TierCoverage    map[string]bool `json:"tier_coverage" jsonschema:"whether each quality tier has a bucket"`
	Buckets         []StorageBucket `json:"buckets"`
	Count           int             `json:"count"`
	IncludeDisabled bool            `json:"include_disabled"`
	Truncated       bool            `json:"truncated,omitempty" jsonschema:"more buckets were listed than the 200 returned"`
}

// storageMeta points open_storage at the Storage template, visible to models
// and Apps hosts alike; the app refreshes by calling the tool again.
func storageMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.StorageURI, "visibility": []string{"model", "app"}}}
}

func registerStorage(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_storage_buckets", description: descListStorageBuckets, annotations: readOnly()}, appVisible(),
		func(ctx context.Context, req *mcp.CallToolRequest, in storageArgs) (*mcp.CallToolResult, StorageOutput, error) {
			out, err := storage(ctx, req, d, in.IncludeDisabled)
			if err != nil {
				return nil, StorageOutput{}, err
			}
			return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: storageSummary(out)}}}, out, nil
		})
	addTyped(r, toolSpec{name: "open_storage", description: descOpenStorage, annotations: readOnly()}, storageMeta(),
		func(ctx context.Context, req *mcp.CallToolRequest, in storageArgs) (*mcp.CallToolResult, StorageOutput, error) {
			out, err := storage(ctx, req, d, in.IncludeDisabled)
			if err != nil {
				return nil, StorageOutput{}, err
			}
			text := storageSummary(out) + " Select a bucket in Catalyst Storage for its details."
			return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: text}}}, out, nil
		})
}

// storage is GET /storage/status then GET /storage/buckets, projected.
func storage(ctx context.Context, req *mcp.CallToolRequest, d Deps, includeDisabled bool) (StorageOutput, error) {
	statusBody, err := storageGet(ctx, req, d, proxy.Request{Method: http.MethodGet, Path: "/storage/status", Route: "/storage/status"})
	if err != nil {
		return StorageOutput{}, err
	}
	var status struct {
		BucketCount   int             `json:"bucket_count"`
		DefaultBucket string          `json:"default_bucket"`
		TierCoverage  map[string]bool `json:"tier_coverage"`
	}
	if err := json.Unmarshal(statusBody, &status); err != nil {
		return StorageOutput{}, toolFailure{text: "unexpected /storage/status response"}
	}
	query := url.Values{"include_disabled": {"false"}}
	if includeDisabled {
		query.Set("include_disabled", "true")
	}
	listBody, err := storageGet(ctx, req, d, proxy.Request{Method: http.MethodGet, Path: "/storage/buckets", Route: "/storage/buckets", Query: query})
	if err != nil {
		return StorageOutput{}, err
	}
	var list struct {
		Buckets []map[string]any `json:"buckets"`
	}
	if err := json.Unmarshal(listBody, &list); err != nil {
		return StorageOutput{}, toolFailure{text: "unexpected /storage/buckets response"}
	}
	out := StorageOutput{
		BucketCount:     max(status.BucketCount, 0),
		DefaultBucket:   bucketText(status.DefaultBucket, maxBucketTextRunes),
		TierCoverage:    tierCoverage(status.TierCoverage),
		Buckets:         []StorageBucket{},
		IncludeDisabled: includeDisabled,
	}
	for _, row := range list.Buckets {
		b, ok := projectBucket(row)
		if !ok {
			continue
		}
		if len(out.Buckets) == maxListedBuckets {
			out.Truncated = true
			break
		}
		out.Buckets = append(out.Buckets, b)
	}
	out.Count = len(out.Buckets)
	return out, nil
}

func storageGet(ctx context.Context, req *mcp.CallToolRequest, d Deps, upstream proxy.Request) ([]byte, error) {
	resp, err := d.Proxy.CallRaw(ctx, req, upstream)
	if err != nil {
		return nil, err
	}
	if resp.Status >= 400 {
		return nil, failureFrom(resp)
	}
	return resp.Body, nil
}

// tierCoverage keeps only token-shaped tier names; a missing map is empty.
func tierCoverage(m map[string]bool) map[string]bool {
	out := map[string]bool{}
	for tier, covered := range m {
		if bucketTokenPattern.MatchString(tier) {
			out[tier] = covered
		}
	}
	return out
}

// projectBucket builds the projection of one row; ok is false without a
// valid id, name and S3 bucket name.
func projectBucket(row map[string]any) (StorageBucket, bool) {
	id, _ := row["id"].(string)
	if !bucketUUIDPattern.MatchString(id) {
		return StorageBucket{}, false
	}
	b := StorageBucket{
		ID:              id,
		Name:            bucketText(row["name"], maxBucketTextRunes),
		BucketName:      bucketText(row["bucket_name"], maxBucketTextRunes),
		Endpoint:        bucketEndpoint(row["endpoint"]),
		Region:          bucketText(row["region"], maxBucketTextRunes),
		Tiers:           bucketTokens(row["tiers"]),
		Priority:        bucketInt(row["priority"]),
		WarehousePrefix: bucketText(row["warehouse_prefix"], maxBucketTextRunes),
		Status:          bucketToken(row["status"]),
		IsDefault:       row["is_default"] == true,
		Category:        bucketToken(row["category"]),
		Description:     bucketText(row["description"], maxBucketDescRunes),
	}
	b.HasCustomCredentials = row["has_custom_credentials"] == true
	if b.Name == "" || b.BucketName == "" || b.Endpoint == "" {
		return StorageBucket{}, false
	}
	return b, true
}

// bucketEndpoint reduces an S3 endpoint to scheme and host (with port):
// userinfo, path, query and fragment never pass, and anything that is not
// an http(s) URL with a host is "" (the bucket is then dropped).
func bucketEndpoint(v any) string {
	raw := bucketText(v, maxBucketTextRunes)
	if raw == "" {
		return ""
	}
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" || u.User != nil {
		return ""
	}
	return u.Scheme + "://" + u.Host
}

// bucketText is a string value with control characters removed, cut to
// maxRunes; anything that is not a string is "".
func bucketText(v any, maxRunes int) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	s = strings.Map(func(r rune) rune {
		if r < 0x20 || r == 0x7f {
			return -1
		}
		return r
	}, s)
	s = strings.TrimSpace(s)
	if runes := []rune(s); len(runes) > maxRunes {
		s = string(runes[:maxRunes])
	}
	return s
}

func bucketToken(v any) string {
	s, _ := v.(string)
	if bucketTokenPattern.MatchString(s) {
		return s
	}
	return ""
}

func bucketTokens(v any) []string {
	items, _ := v.([]any)
	out := []string{}
	for _, it := range items {
		if tok := bucketToken(it); tok != "" && len(out) < maxBucketTiers {
			out = append(out, tok)
		}
	}
	return out
}

func bucketInt(v any) int64 {
	f, ok := v.(float64)
	if !ok || f < 0 || f != float64(int64(f)) {
		return 0
	}
	return int64(f)
}

// storageSummary holds counts and tier names only: bucket names, the
// default's included, are the operator's text and stay in structuredContent.
func storageSummary(out StorageOutput) string {
	var covered, uncovered []string
	for tier, ok := range out.TierCoverage {
		if ok {
			covered = append(covered, tier)
		} else {
			uncovered = append(uncovered, tier)
		}
	}
	sort.Strings(covered)
	sort.Strings(uncovered)
	s := fmt.Sprintf("%d buckets", out.Count)
	if out.IncludeDisabled {
		s += " (disabled included)"
	}
	if out.Truncated {
		s += " (list truncated)"
	}
	if out.DefaultBucket != "" {
		s += ", a default bucket is set"
	} else {
		s += ", no default bucket"
	}
	s += "; tiers covered: " + orNone(covered) + "; not covered: " + orNone(uncovered) + "."
	return s
}

func orNone(items []string) string {
	if len(items) == 0 {
		return "none"
	}
	return strings.Join(items, ", ")
}
