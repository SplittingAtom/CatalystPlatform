package models

import (
	"encoding/json"
	"testing"
	"time"
)

func strPtr(s string) *string { return &s }
func intPtr(i int) *int       { return &i }
func boolPtr(b bool) *bool    { return &b }

// ---------------------------------------------------------------------------
// TableRef.Identifier
// ---------------------------------------------------------------------------

func TestTableRef_Identifier(t *testing.T) {
	tests := []struct {
		name string
		ref  TableRef
		want string
	}{
		{"standard", TableRef{"baseball", "mlb", "batting"}, "baseball.mlb.batting"},
		{"single char", TableRef{"a", "b", "c"}, "a.b.c"},
		{"underscores", TableRef{"catalog", "ns_raw", "my_table"}, "catalog.ns_raw.my_table"},
		{"empty fields", TableRef{"", "", ""}, ".."},
		{"one empty", TableRef{"cat", "", "tbl"}, "cat..tbl"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := tt.ref.Identifier()
			if got != tt.want {
				t.Errorf("Identifier() = %q, want %q", got, tt.want)
			}
		})
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – Policy
// ---------------------------------------------------------------------------

func TestPolicy_JSONRoundTrip(t *testing.T) {
	now := time.Date(2025, 6, 15, 12, 0, 0, 0, time.UTC)
	p := Policy{
		ID:               "pol-1",
		Name:             "deny sensitive",
		Description:      "blocks PII tables",
		PolicyType:       "access",
		CatalogPattern:   "*",
		NamespacePattern: "pii_*",
		TablePattern:     "*",
		Effect:           "deny",
		Priority:         100,
		IsEnabled:        true,
		Principals:       []Principal{{ID: 1, PolicyID: "pol-1", UserID: strPtr("u1")}},
		MaskingColumns:   []string{"ssn", "email"},
		MaskingFunction:  "redact",
		MaskingConfig:    map[string]interface{}{"replacement": "***"},
		CreatedBy:        strPtr("admin"),
		UpdatedBy:        strPtr("admin"),
		CreatedAt:        now,
		UpdatedAt:        now,
	}

	data, err := json.Marshal(p)
	if err != nil {
		t.Fatalf("Marshal: %v", err)
	}

	var got Policy
	if err := json.Unmarshal(data, &got); err != nil {
		t.Fatalf("Unmarshal: %v", err)
	}

	if got.ID != p.ID {
		t.Errorf("ID: %s", got.ID)
	}
	if got.Name != p.Name {
		t.Errorf("Name: %s", got.Name)
	}
	if got.Description != p.Description {
		t.Errorf("Description: %s", got.Description)
	}
	if got.PolicyType != p.PolicyType {
		t.Errorf("PolicyType: %s", got.PolicyType)
	}
	if got.Effect != p.Effect {
		t.Errorf("Effect: %s", got.Effect)
	}
	if got.Priority != p.Priority {
		t.Errorf("Priority: %d", got.Priority)
	}
	if !got.IsEnabled {
		t.Error("IsEnabled should be true")
	}
	if len(got.Principals) != 1 || *got.Principals[0].UserID != "u1" {
		t.Errorf("Principals: %+v", got.Principals)
	}
	if len(got.MaskingColumns) != 2 {
		t.Errorf("MaskingColumns: %v", got.MaskingColumns)
	}
	if got.MaskingFunction != "redact" {
		t.Errorf("MaskingFunction: %s", got.MaskingFunction)
	}
	if got.MaskingConfig["replacement"] != "***" {
		t.Errorf("MaskingConfig: %v", got.MaskingConfig)
	}
	if *got.CreatedBy != "admin" {
		t.Errorf("CreatedBy: %v", got.CreatedBy)
	}
}

func TestPolicy_JSONOmitsEmptyFields(t *testing.T) {
	p := Policy{
		ID:         "pol-2",
		Name:       "minimal",
		PolicyType: "access",
		Effect:     "allow",
	}
	data, err := json.Marshal(p)
	if err != nil {
		t.Fatalf("Marshal: %v", err)
	}

	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	// description has omitempty → should be absent when empty
	if _, ok := raw["description"]; ok {
		t.Error("empty description should be omitted")
	}
	// principals has omitempty → should be absent when nil
	if _, ok := raw["principals"]; ok {
		t.Error("nil principals should be omitted")
	}
	// masking_function has omitempty → should be absent when empty
	if _, ok := raw["masking_function"]; ok {
		t.Error("empty masking_function should be omitted")
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – Principal
// ---------------------------------------------------------------------------

func TestPrincipal_JSONUserPrincipal(t *testing.T) {
	pr := Principal{ID: 1, PolicyID: "pol-1", UserID: strPtr("user-42")}
	data, _ := json.Marshal(pr)
	var got Principal
	json.Unmarshal(data, &got)

	if got.ID != 1 || got.PolicyID != "pol-1" {
		t.Errorf("basic fields: %+v", got)
	}
	if got.UserID == nil || *got.UserID != "user-42" {
		t.Errorf("UserID: %v", got.UserID)
	}
	if got.GroupID != nil {
		t.Errorf("GroupID should be nil, got %v", got.GroupID)
	}
}

func TestPrincipal_JSONGroupPrincipal(t *testing.T) {
	pr := Principal{ID: 2, PolicyID: "pol-1", GroupID: strPtr("grp-7")}
	data, _ := json.Marshal(pr)
	var got Principal
	json.Unmarshal(data, &got)

	if got.GroupID == nil || *got.GroupID != "grp-7" {
		t.Errorf("GroupID: %v", got.GroupID)
	}
	if got.UserID != nil {
		t.Errorf("UserID should be nil, got %v", got.UserID)
	}
}

func TestPrincipal_JSONOmitsNilPointers(t *testing.T) {
	pr := Principal{ID: 3, PolicyID: "pol-1"}
	data, _ := json.Marshal(pr)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	if _, ok := raw["group_id"]; ok {
		t.Error("nil group_id should be omitted")
	}
	if _, ok := raw["user_id"]; ok {
		t.Error("nil user_id should be omitted")
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – TableRef
// ---------------------------------------------------------------------------

func TestTableRef_JSONRoundTrip(t *testing.T) {
	ref := TableRef{Catalog: "baseball", Namespace: "mlb", Table: "batting"}
	data, _ := json.Marshal(ref)
	var got TableRef
	json.Unmarshal(data, &got)

	if got != ref {
		t.Errorf("got %+v, want %+v", got, ref)
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – EvalRequest
// ---------------------------------------------------------------------------

func TestEvalRequest_JSONRoundTrip(t *testing.T) {
	req := EvalRequest{
		UserID:       "user-1",
		UserGroups:   []string{"admin", "dev"},
		IsSuperAdmin: true,
		Tables:       []TableRef{{Catalog: "c", Namespace: "n", Table: "t"}},
	}
	data, _ := json.Marshal(req)
	var got EvalRequest
	json.Unmarshal(data, &got)

	if got.UserID != "user-1" {
		t.Errorf("UserID: %s", got.UserID)
	}
	if len(got.UserGroups) != 2 || got.UserGroups[0] != "admin" {
		t.Errorf("UserGroups: %v", got.UserGroups)
	}
	if !got.IsSuperAdmin {
		t.Error("IsSuperAdmin should be true")
	}
	if len(got.Tables) != 1 || got.Tables[0].Catalog != "c" {
		t.Errorf("Tables: %v", got.Tables)
	}
}

func TestEvalRequest_JSONEmptyGroups(t *testing.T) {
	req := EvalRequest{UserID: "u"}
	data, _ := json.Marshal(req)
	var got EvalRequest
	json.Unmarshal(data, &got)

	if got.IsSuperAdmin {
		t.Error("IsSuperAdmin should default to false")
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – EvalResult
// ---------------------------------------------------------------------------

func TestEvalResult_JSONAllowed(t *testing.T) {
	r := EvalResult{Table: "c.n.t", Allowed: true, MatchedPolicy: "pol-1"}
	data, _ := json.Marshal(r)
	var got EvalResult
	json.Unmarshal(data, &got)

	if !got.Allowed || got.MatchedPolicy != "pol-1" {
		t.Errorf("got %+v", got)
	}
}

func TestEvalResult_JSONDenied(t *testing.T) {
	r := EvalResult{Table: "c.n.t", Allowed: false, MatchedPolicy: "pol-2", DenialReason: "blocked"}
	data, _ := json.Marshal(r)
	var got EvalResult
	json.Unmarshal(data, &got)

	if got.Allowed {
		t.Error("should be denied")
	}
	if got.DenialReason != "blocked" {
		t.Errorf("DenialReason: %s", got.DenialReason)
	}
}

func TestEvalResult_JSONOmitsEmpty(t *testing.T) {
	r := EvalResult{Table: "t", Allowed: true}
	data, _ := json.Marshal(r)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	if _, ok := raw["matched_policy"]; ok {
		t.Error("empty matched_policy should be omitted")
	}
	if _, ok := raw["denial_reason"]; ok {
		t.Error("empty denial_reason should be omitted")
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – MaskingDirective
// ---------------------------------------------------------------------------

func TestMaskingDirective_JSONRoundTrip(t *testing.T) {
	d := MaskingDirective{
		Table:         "c.n.t",
		Column:        "ssn",
		Function:      "redact",
		Config:        map[string]interface{}{"char": "X"},
		MatchedPolicy: "pol-mask",
	}
	data, _ := json.Marshal(d)
	var got MaskingDirective
	json.Unmarshal(data, &got)

	if got.Table != "c.n.t" || got.Column != "ssn" || got.Function != "redact" {
		t.Errorf("basic fields: %+v", got)
	}
	if got.Config["char"] != "X" {
		t.Errorf("Config: %v", got.Config)
	}
	if got.MatchedPolicy != "pol-mask" {
		t.Errorf("MatchedPolicy: %s", got.MatchedPolicy)
	}
}

func TestMaskingDirective_JSONNilConfig(t *testing.T) {
	d := MaskingDirective{Table: "t", Column: "c", Function: "nullify"}
	data, _ := json.Marshal(d)
	var got MaskingDirective
	json.Unmarshal(data, &got)

	if got.Config != nil {
		t.Errorf("nil Config should unmarshal as nil, got %v", got.Config)
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – EvalResponse
// ---------------------------------------------------------------------------

func TestEvalResponse_JSONWithMasking(t *testing.T) {
	resp := EvalResponse{
		Results: []EvalResult{{Table: "t1", Allowed: true}},
		Masking: []MaskingDirective{{Table: "t1", Column: "age", Function: "hash"}},
	}
	data, _ := json.Marshal(resp)
	var got EvalResponse
	json.Unmarshal(data, &got)

	if len(got.Results) != 1 || len(got.Masking) != 1 {
		t.Errorf("got results=%d masking=%d", len(got.Results), len(got.Masking))
	}
}

func TestEvalResponse_JSONOmitsMaskingWhenNil(t *testing.T) {
	resp := EvalResponse{Results: []EvalResult{{Table: "t", Allowed: true}}}
	data, _ := json.Marshal(resp)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	if _, ok := raw["masking"]; ok {
		t.Error("nil masking should be omitted")
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – PolicyCreate
// ---------------------------------------------------------------------------

func TestPolicyCreate_JSONRoundTrip(t *testing.T) {
	pc := PolicyCreate{
		Name:             "mask ssn",
		Description:      "masks SSN column",
		PolicyType:       "masking",
		CatalogPattern:   "*",
		NamespacePattern: "*",
		TablePattern:     "*",
		Effect:           "mask",
		Priority:         50,
		IsEnabled:        true,
		GroupIDs:         []string{"g1"},
		UserIDs:          []string{"u1", "u2"},
		MaskingColumns:   []string{"ssn"},
		MaskingFunction:  "partial",
		MaskingConfig:    map[string]interface{}{"show_last": float64(4)},
	}
	data, _ := json.Marshal(pc)
	var got PolicyCreate
	json.Unmarshal(data, &got)

	if got.Name != "mask ssn" {
		t.Errorf("Name: %s", got.Name)
	}
	if len(got.GroupIDs) != 1 || got.GroupIDs[0] != "g1" {
		t.Errorf("GroupIDs: %v", got.GroupIDs)
	}
	if len(got.UserIDs) != 2 {
		t.Errorf("UserIDs: %v", got.UserIDs)
	}
	if len(got.MaskingColumns) != 1 || got.MaskingColumns[0] != "ssn" {
		t.Errorf("MaskingColumns: %v", got.MaskingColumns)
	}
	if got.MaskingConfig["show_last"] != float64(4) {
		t.Errorf("MaskingConfig: %v", got.MaskingConfig)
	}
}

func TestPolicyCreate_JSONOmitsEmpty(t *testing.T) {
	pc := PolicyCreate{Name: "min", PolicyType: "access", Effect: "allow"}
	data, _ := json.Marshal(pc)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	for _, field := range []string{"description", "group_ids", "user_ids", "masking_columns", "masking_function", "masking_config"} {
		if _, ok := raw[field]; ok {
			t.Errorf("empty %s should be omitted", field)
		}
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – PolicyUpdate
// ---------------------------------------------------------------------------

func TestPolicyUpdate_JSONPartialFields(t *testing.T) {
	pu := PolicyUpdate{
		Name:     strPtr("new name"),
		Priority: intPtr(200),
	}
	data, _ := json.Marshal(pu)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	if raw["name"] != "new name" {
		t.Errorf("name: %v", raw["name"])
	}
	if raw["priority"] != float64(200) {
		t.Errorf("priority: %v", raw["priority"])
	}
	// Unset fields should be omitted.
	for _, field := range []string{"description", "effect", "is_enabled", "catalog_pattern"} {
		if _, ok := raw[field]; ok {
			t.Errorf("unset %s should be omitted", field)
		}
	}
}

func TestPolicyUpdate_JSONAllFields(t *testing.T) {
	pu := PolicyUpdate{
		Name:             strPtr("full"),
		Description:      strPtr("desc"),
		PolicyType:       strPtr("masking"),
		CatalogPattern:   strPtr("*"),
		NamespacePattern: strPtr("ns_*"),
		TablePattern:     strPtr("tbl"),
		Effect:           strPtr("mask"),
		Priority:         intPtr(10),
		IsEnabled:        boolPtr(false),
		GroupIDs:         []string{"g1"},
		UserIDs:          []string{"u1"},
		MaskingColumns:   []string{"col1"},
		MaskingFunction:  strPtr("hash"),
		MaskingConfig:    map[string]interface{}{"algo": "sha256"},
	}
	data, _ := json.Marshal(pu)
	var got PolicyUpdate
	json.Unmarshal(data, &got)

	if *got.Name != "full" {
		t.Errorf("Name: %v", got.Name)
	}
	if *got.IsEnabled {
		t.Error("IsEnabled should be false")
	}
	if *got.MaskingFunction != "hash" {
		t.Errorf("MaskingFunction: %v", got.MaskingFunction)
	}
	if got.MaskingConfig["algo"] != "sha256" {
		t.Errorf("MaskingConfig: %v", got.MaskingConfig)
	}
}

func TestPolicyUpdate_JSONEmptyIsMinimal(t *testing.T) {
	pu := PolicyUpdate{}
	data, _ := json.Marshal(pu)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	// All pointer/slice/map fields have omitempty, so empty update should be very small.
	// Only zero-value non-omitempty fields would appear — there are none in PolicyUpdate.
	if len(raw) != 0 {
		t.Errorf("expected empty JSON object, got %d keys: %v", len(raw), raw)
	}
}

// ---------------------------------------------------------------------------
// JSON serialization – AuditEntry
// ---------------------------------------------------------------------------

func TestAuditEntry_JSONRoundTrip(t *testing.T) {
	ts := time.Date(2025, 8, 10, 14, 30, 0, 0, time.UTC)
	e := AuditEntry{
		ID:              42,
		PolicyID:        strPtr("pol-1"),
		PolicyName:      "deny pii",
		UserID:          "user-7",
		UserEmail:       "user@example.com",
		TableIdentifier: "cat.ns.tbl",
		Effect:          "deny",
		Reason:          "PII blocked",
		IPAddress:       "192.168.1.1",
		EvaluatedAt:     ts,
	}
	data, _ := json.Marshal(e)
	var got AuditEntry
	json.Unmarshal(data, &got)

	if got.ID != 42 {
		t.Errorf("ID: %d", got.ID)
	}
	if got.PolicyID == nil || *got.PolicyID != "pol-1" {
		t.Errorf("PolicyID: %v", got.PolicyID)
	}
	if got.UserID != "user-7" {
		t.Errorf("UserID: %s", got.UserID)
	}
	if got.UserEmail != "user@example.com" {
		t.Errorf("UserEmail: %s", got.UserEmail)
	}
	if got.Effect != "deny" {
		t.Errorf("Effect: %s", got.Effect)
	}
	if got.Reason != "PII blocked" {
		t.Errorf("Reason: %s", got.Reason)
	}
	if got.IPAddress != "192.168.1.1" {
		t.Errorf("IPAddress: %s", got.IPAddress)
	}
	if !got.EvaluatedAt.Equal(ts) {
		t.Errorf("EvaluatedAt: %v", got.EvaluatedAt)
	}
}

func TestAuditEntry_JSONOmitsEmpty(t *testing.T) {
	e := AuditEntry{UserID: "u", TableIdentifier: "t", Effect: "allow"}
	data, _ := json.Marshal(e)
	var raw map[string]interface{}
	json.Unmarshal(data, &raw)

	if _, ok := raw["policy_id"]; ok {
		t.Error("nil policy_id should be omitted")
	}
	if _, ok := raw["policy_name"]; ok {
		t.Error("empty policy_name should be omitted")
	}
	if _, ok := raw["reason"]; ok {
		t.Error("empty reason should be omitted")
	}
	if _, ok := raw["ip_address"]; ok {
		t.Error("empty ip_address should be omitted")
	}
}

func TestAuditEntry_JSONNilPolicyID(t *testing.T) {
	// Allowed entries may have no matched policy.
	e := AuditEntry{UserID: "u", Effect: "allow"}
	data, _ := json.Marshal(e)
	var got AuditEntry
	json.Unmarshal(data, &got)

	if got.PolicyID != nil {
		t.Errorf("PolicyID should be nil, got %v", got.PolicyID)
	}
}

// ---------------------------------------------------------------------------
// Zero value behavior
// ---------------------------------------------------------------------------

func TestPolicy_ZeroValue(t *testing.T) {
	var p Policy
	if p.ID != "" || p.IsEnabled || p.Priority != 0 {
		t.Errorf("zero value unexpected: %+v", p)
	}
	if p.Principals != nil {
		t.Error("zero Principals should be nil")
	}
	if p.MaskingColumns != nil {
		t.Error("zero MaskingColumns should be nil")
	}
	if p.MaskingConfig != nil {
		t.Error("zero MaskingConfig should be nil")
	}
}

func TestEvalResult_ZeroValue(t *testing.T) {
	var r EvalResult
	if r.Allowed {
		t.Error("zero Allowed should be false")
	}
	if r.Table != "" || r.MatchedPolicy != "" || r.DenialReason != "" {
		t.Errorf("zero strings should be empty: %+v", r)
	}
}

func TestTableRef_ZeroValueIdentifier(t *testing.T) {
	var ref TableRef
	if ref.Identifier() != ".." {
		t.Errorf("zero Identifier: %q", ref.Identifier())
	}
}

// ---------------------------------------------------------------------------
// JSON deserialization from external input
// ---------------------------------------------------------------------------

func TestPolicyCreate_JSONFromExternalInput(t *testing.T) {
	input := `{
		"name": "block pii",
		"policy_type": "access",
		"catalog_pattern": "sales",
		"namespace_pattern": "pii_*",
		"table_pattern": "*",
		"effect": "deny",
		"priority": 100,
		"is_enabled": true,
		"group_ids": ["grp-admin"],
		"masking_columns": ["ssn", "email"],
		"masking_function": "redact"
	}`
	var pc PolicyCreate
	if err := json.Unmarshal([]byte(input), &pc); err != nil {
		t.Fatalf("Unmarshal: %v", err)
	}
	if pc.Name != "block pii" {
		t.Errorf("Name: %s", pc.Name)
	}
	if pc.Priority != 100 {
		t.Errorf("Priority: %d", pc.Priority)
	}
	if len(pc.GroupIDs) != 1 || pc.GroupIDs[0] != "grp-admin" {
		t.Errorf("GroupIDs: %v", pc.GroupIDs)
	}
	if len(pc.MaskingColumns) != 2 {
		t.Errorf("MaskingColumns: %v", pc.MaskingColumns)
	}
}

func TestPolicyUpdate_JSONPartialFromInput(t *testing.T) {
	input := `{"name": "updated", "priority": 50}`
	var pu PolicyUpdate
	if err := json.Unmarshal([]byte(input), &pu); err != nil {
		t.Fatalf("Unmarshal: %v", err)
	}
	if pu.Name == nil || *pu.Name != "updated" {
		t.Errorf("Name: %v", pu.Name)
	}
	if pu.Priority == nil || *pu.Priority != 50 {
		t.Errorf("Priority: %v", pu.Priority)
	}
	// Fields not in JSON should be nil.
	if pu.Effect != nil {
		t.Errorf("Effect should be nil, got %v", pu.Effect)
	}
	if pu.IsEnabled != nil {
		t.Errorf("IsEnabled should be nil, got %v", pu.IsEnabled)
	}
}

func TestEvalRequest_JSONFromInput(t *testing.T) {
	input := `{
		"user_id": "user-42",
		"user_groups": ["admin", "analysts"],
		"is_super_admin": false,
		"tables": [
			{"catalog": "sales", "namespace": "raw", "table": "orders"},
			{"catalog": "hr", "namespace": "pii", "table": "employees"}
		]
	}`
	var req EvalRequest
	if err := json.Unmarshal([]byte(input), &req); err != nil {
		t.Fatalf("Unmarshal: %v", err)
	}
	if req.UserID != "user-42" {
		t.Errorf("UserID: %s", req.UserID)
	}
	if len(req.Tables) != 2 {
		t.Fatalf("Tables count: %d", len(req.Tables))
	}
	if req.Tables[0].Identifier() != "sales.raw.orders" {
		t.Errorf("Table 0 Identifier: %s", req.Tables[0].Identifier())
	}
	if req.Tables[1].Identifier() != "hr.pii.employees" {
		t.Errorf("Table 1 Identifier: %s", req.Tables[1].Identifier())
	}
}
