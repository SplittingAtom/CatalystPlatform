package engine

import (
	"testing"

	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

func strPtr(s string) *string { return &s }

func makePolicy(id, name, function string, columns []string, priority int) models.Policy {
	return models.Policy{
		ID:               id,
		Name:             name,
		PolicyType:       "masking",
		CatalogPattern:   "*",
		NamespacePattern: "*",
		TablePattern:     "*",
		Effect:           "allow",
		Priority:         priority,
		IsEnabled:        true,
		MaskingColumns:   columns,
		MaskingFunction:  function,
	}
}

func makeReq(tables []models.TableRef, isSuperAdmin bool) models.EvalRequest {
	return models.EvalRequest{
		UserID:       "u-1",
		UserGroups:   []string{"g-1"},
		IsSuperAdmin: isSuperAdmin,
		Tables:       tables,
	}
}

func table(catalog, ns, tbl string) models.TableRef {
	return models.TableRef{Catalog: catalog, Namespace: ns, Table: tbl}
}

func findDirective(directives []models.MaskingDirective, column string) *models.MaskingDirective {
	for _, d := range directives {
		if d.Column == column {
			return &d
		}
	}
	return nil
}

// ===========================================================================
// EvaluateMasking
// ===========================================================================

func TestEvaluateMasking_SuperAdminReturnsNil(t *testing.T) {
	policies := []models.Policy{makePolicy("p-1", "mask emails", "redact", []string{"email"}, 10)}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, true)

	result := EvaluateMasking(req, policies)

	if result != nil {
		t.Fatalf("expected nil for super admin, got %v", result)
	}
}

func TestEvaluateMasking_NoMaskingPoliciesReturnsNil(t *testing.T) {
	accessOnly := []models.Policy{{
		ID:               "p-1",
		PolicyType:       "access",
		CatalogPattern:   "*",
		NamespacePattern: "*",
		TablePattern:     "*",
		Effect:           "deny",
		IsEnabled:        true,
	}}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	result := EvaluateMasking(req, accessOnly)

	if result != nil {
		t.Fatalf("expected nil when no masking policies, got %v", result)
	}
}

func TestEvaluateMasking_EmptyPoliciesReturnsNil(t *testing.T) {
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	result := EvaluateMasking(req, nil)

	if result != nil {
		t.Fatalf("expected nil for empty policies, got %v", result)
	}
}

func TestEvaluateMasking_SingleColumnSinglePolicy(t *testing.T) {
	policies := []models.Policy{makePolicy("p-1", "mask emails", "redact", []string{"email"}, 10)}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Column != "email" {
		t.Errorf("expected column 'email', got %q", directives[0].Column)
	}
	if directives[0].Function != "redact" {
		t.Errorf("expected function 'redact', got %q", directives[0].Function)
	}
	if directives[0].MatchedPolicy != "p-1" {
		t.Errorf("expected matched_policy 'p-1', got %q", directives[0].MatchedPolicy)
	}
	if directives[0].Table != "c.n.t" {
		t.Errorf("expected table 'c.n.t', got %q", directives[0].Table)
	}
}

func TestEvaluateMasking_MultipleColumns(t *testing.T) {
	policies := []models.Policy{
		makePolicy("p-1", "mask PII", "redact", []string{"email", "ssn", "phone"}, 10),
	}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 3 {
		t.Fatalf("expected 3 directives, got %d", len(directives))
	}
}

func TestEvaluateMasking_HighestPriorityWinsPerColumn(t *testing.T) {
	policies := []models.Policy{
		makePolicy("p-low", "low", "nullify", []string{"email"}, 1),
		makePolicy("p-high", "high", "hash", []string{"email"}, 100),
	}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Function != "hash" {
		t.Errorf("expected function 'hash' (high priority), got %q", directives[0].Function)
	}
	if directives[0].MatchedPolicy != "p-high" {
		t.Errorf("expected matched_policy 'p-high', got %q", directives[0].MatchedPolicy)
	}
}

func TestEvaluateMasking_DifferentColumnsFromDifferentPolicies(t *testing.T) {
	policies := []models.Policy{
		makePolicy("p-1", "mask email", "redact", []string{"email"}, 10),
		makePolicy("p-2", "mask ssn", "partial", []string{"ssn"}, 20),
	}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 2 {
		t.Fatalf("expected 2 directives, got %d", len(directives))
	}

	emailD := findDirective(directives, "email")
	ssnD := findDirective(directives, "ssn")

	if emailD == nil {
		t.Fatal("missing directive for 'email'")
	}
	if ssnD == nil {
		t.Fatal("missing directive for 'ssn'")
	}
	if emailD.Function != "redact" {
		t.Errorf("expected email function 'redact', got %q", emailD.Function)
	}
	if ssnD.Function != "partial" {
		t.Errorf("expected ssn function 'partial', got %q", ssnD.Function)
	}
}

func TestEvaluateMasking_CaseInsensitiveColumnDedup(t *testing.T) {
	policies := []models.Policy{
		makePolicy("p-1", "mask EMAIL", "redact", []string{"EMAIL"}, 10),
		makePolicy("p-2", "mask email", "hash", []string{"email"}, 5),
	}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive (case-insensitive dedup), got %d", len(directives))
	}
	// p-1 has higher priority (10 > 5), should win
	if directives[0].Function != "redact" {
		t.Errorf("expected function 'redact', got %q", directives[0].Function)
	}
}

func TestEvaluateMasking_MultipleTables(t *testing.T) {
	policies := []models.Policy{
		makePolicy("p-1", "mask emails", "redact", []string{"email"}, 10),
	}
	req := makeReq([]models.TableRef{
		table("c", "n", "t1"),
		table("c", "n", "t2"),
	}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 2 {
		t.Fatalf("expected 2 directives (one per table), got %d", len(directives))
	}

	tables := map[string]bool{}
	for _, d := range directives {
		tables[d.Table] = true
	}
	if !tables["c.n.t1"] {
		t.Error("missing directive for table c.n.t1")
	}
	if !tables["c.n.t2"] {
		t.Error("missing directive for table c.n.t2")
	}
}

func TestEvaluateMasking_NonMatchingTablePatternSkipped(t *testing.T) {
	policies := []models.Policy{{
		ID:               "p-1",
		PolicyType:       "masking",
		CatalogPattern:   "sales",
		NamespacePattern: "*",
		TablePattern:     "*",
		Effect:           "allow",
		Priority:         10,
		IsEnabled:        true,
		MaskingColumns:   []string{"email"},
		MaskingFunction:  "redact",
	}}
	req := makeReq([]models.TableRef{table("baseball", "mlb", "batting")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for non-matching catalog, got %d", len(directives))
	}
}

func TestEvaluateMasking_DisabledPolicySkipped(t *testing.T) {
	p := makePolicy("p-1", "disabled", "redact", []string{"email"}, 10)
	p.IsEnabled = false
	policies := []models.Policy{p}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for disabled policy, got %d", len(directives))
	}
}

func TestEvaluateMasking_NilMaskingConfigBecomesEmptyMap(t *testing.T) {
	p := makePolicy("p-1", "mask", "redact", []string{"email"}, 10)
	p.MaskingConfig = nil
	policies := []models.Policy{p}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Config == nil {
		t.Error("expected non-nil Config map, got nil")
	}
}

func TestEvaluateMasking_ConfigPreserved(t *testing.T) {
	p := makePolicy("p-1", "mask", "partial", []string{"ssn"}, 10)
	p.MaskingConfig = map[string]interface{}{"show_last": 4, "mask_char": "#"}
	policies := []models.Policy{p}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Config["show_last"] != 4 {
		t.Errorf("expected show_last=4, got %v", directives[0].Config["show_last"])
	}
	if directives[0].Config["mask_char"] != "#" {
		t.Errorf("expected mask_char='#', got %v", directives[0].Config["mask_char"])
	}
}

func TestEvaluateMasking_PrincipalFiltering(t *testing.T) {
	// Policy targeted at a different user — should not match
	p := makePolicy("p-1", "mask", "redact", []string{"email"}, 10)
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-1",
		UserID:   strPtr("other-user"),
	}}
	policies := []models.Policy{p}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives (principal mismatch), got %d", len(directives))
	}
}

func TestEvaluateMasking_PrincipalMatchesByGroup(t *testing.T) {
	p := makePolicy("p-1", "mask", "redact", []string{"email"}, 10)
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-1",
		GroupID:  strPtr("g-1"),
	}}
	policies := []models.Policy{p}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive (group match), got %d", len(directives))
	}
}

func TestEvaluateMasking_AccessPoliciesIgnored(t *testing.T) {
	policies := []models.Policy{
		{
			ID:               "p-access",
			PolicyType:       "access",
			CatalogPattern:   "*",
			NamespacePattern: "*",
			TablePattern:     "*",
			Effect:           "deny",
			IsEnabled:        true,
		},
		makePolicy("p-mask", "mask", "redact", []string{"email"}, 10),
	}
	req := makeReq([]models.TableRef{table("c", "n", "t")}, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive (only masking policy), got %d", len(directives))
	}
	if directives[0].MatchedPolicy != "p-mask" {
		t.Errorf("expected matched_policy 'p-mask', got %q", directives[0].MatchedPolicy)
	}
}

func TestEvaluateMasking_NoTablesReturnsNil(t *testing.T) {
	policies := []models.Policy{makePolicy("p-1", "mask", "redact", []string{"email"}, 10)}
	req := makeReq(nil, false)

	directives := EvaluateMasking(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for no tables, got %d", len(directives))
	}
}
