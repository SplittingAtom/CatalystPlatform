package engine

import (
	"strings"
	"testing"

	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

func rowFilterPolicy(id, name string, priority int, catalog, ns, tbl, expr string) models.Policy {
	return models.Policy{
		ID:               id,
		Name:             name,
		PolicyType:       "row_filter",
		CatalogPattern:   catalog,
		NamespacePattern: ns,
		TablePattern:     tbl,
		Effect:           "allow",
		Priority:         priority,
		IsEnabled:        true,
		FilterExpression: expr,
	}
}

func rfReq(userID string, groups []string, isSuperAdmin bool, tables []models.TableRef) models.EvalRequest {
	return models.EvalRequest{
		UserID:         userID,
		UserGroups:     groups,
		IsSuperAdmin:   isSuperAdmin,
		Tables:         tables,
		UserEmail:      "alice@example.com",
		UserGroupNames: []string{"engineering", "data-team"},
	}
}

func rfTable(catalog, ns, tbl string) models.TableRef {
	return models.TableRef{Catalog: catalog, Namespace: ns, Table: tbl}
}

// ===========================================================================
// EvaluateRowFilters — Super Admin
// ===========================================================================

func TestEvaluateRowFilters_SuperAdminReturnsNil(t *testing.T) {
	policies := []models.Policy{rowFilterPolicy("p-1", "filter", 10, "*", "*", "*", "dept = 'eng'")}
	req := rfReq("u-1", nil, true, []models.TableRef{rfTable("c", "n", "t")})

	result := EvaluateRowFilters(req, policies)

	if result != nil {
		t.Fatalf("expected nil for super admin, got %v", result)
	}
}

// ===========================================================================
// EvaluateRowFilters — No Policies
// ===========================================================================

func TestEvaluateRowFilters_NoPoliciesReturnsNil(t *testing.T) {
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	result := EvaluateRowFilters(req, nil)

	if result != nil {
		t.Fatalf("expected nil for empty policies, got %v", result)
	}
}

func TestEvaluateRowFilters_OnlyAccessPoliciesReturnsNil(t *testing.T) {
	policies := []models.Policy{{
		ID:               "p-1",
		PolicyType:       "access",
		CatalogPattern:   "*",
		NamespacePattern: "*",
		TablePattern:     "*",
		Effect:           "deny",
		IsEnabled:        true,
	}}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	result := EvaluateRowFilters(req, policies)

	if result != nil {
		t.Fatalf("expected nil when no row_filter policies, got %v", result)
	}
}

// ===========================================================================
// EvaluateRowFilters — Single Table
// ===========================================================================

func TestEvaluateRowFilters_SingleTableSinglePolicy(t *testing.T) {
	policies := []models.Policy{rowFilterPolicy("p-1", "dept filter", 10, "*", "*", "*", "dept = 'eng'")}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Table != "c.n.t" {
		t.Errorf("expected table 'c.n.t', got %q", directives[0].Table)
	}
	if directives[0].Expression != "dept = 'eng'" {
		t.Errorf("expected expression \"dept = 'eng'\", got %q", directives[0].Expression)
	}
	if directives[0].MatchedPolicy != "p-1" {
		t.Errorf("expected matched_policy 'p-1', got %q", directives[0].MatchedPolicy)
	}
}

// ===========================================================================
// EvaluateRowFilters — Priority
// ===========================================================================

func TestEvaluateRowFilters_HighestPriorityWins(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-low", "low priority", 1, "*", "*", "*", "status = 'active'"),
		rowFilterPolicy("p-high", "high priority", 100, "*", "*", "*", "status = 'public'"),
	}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].MatchedPolicy != "p-high" {
		t.Errorf("expected matched_policy 'p-high', got %q", directives[0].MatchedPolicy)
	}
	if directives[0].Expression != "status = 'public'" {
		t.Errorf("expected expression from high-priority policy, got %q", directives[0].Expression)
	}
}

// ===========================================================================
// EvaluateRowFilters — Variable Substitution
// ===========================================================================

func TestEvaluateRowFilters_SubstituteUserID(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "user filter", 10, "*", "*", "*", "owner_id = ${user.id}"),
	}
	req := rfReq("user-123", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Expression != "owner_id = 'user-123'" {
		t.Errorf("expected substituted user ID, got %q", directives[0].Expression)
	}
}

func TestEvaluateRowFilters_SubstituteUserEmail(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "email filter", 10, "*", "*", "*", "email = ${user.email}"),
	}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Expression != "email = 'alice@example.com'" {
		t.Errorf("expected substituted email, got %q", directives[0].Expression)
	}
}

func TestEvaluateRowFilters_SubstituteUserGroups(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "group filter", 10, "*", "*", "*", "team IN ${user.groups}"),
	}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	expected := "team IN ('engineering','data-team')"
	if directives[0].Expression != expected {
		t.Errorf("expected %q, got %q", expected, directives[0].Expression)
	}
}

func TestEvaluateRowFilters_SubstituteEmptyGroups(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "group filter", 10, "*", "*", "*", "team IN ${user.groups}"),
	}
	req := models.EvalRequest{
		UserID:         "u-1",
		IsSuperAdmin:   false,
		Tables:         []models.TableRef{rfTable("c", "n", "t")},
		UserGroupNames: nil,
	}

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(directives))
	}
	if directives[0].Expression != "team IN ('')" {
		t.Errorf("expected empty group list, got %q", directives[0].Expression)
	}
}

// ===========================================================================
// EvaluateRowFilters — Multiple Tables
// ===========================================================================

func TestEvaluateRowFilters_MultipleTables(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "filter", 10, "*", "*", "*", "active = true"),
	}
	req := rfReq("u-1", nil, false, []models.TableRef{
		rfTable("c", "n", "t1"),
		rfTable("c", "n", "t2"),
	})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 2 {
		t.Fatalf("expected 2 directives, got %d", len(directives))
	}

	tables := map[string]bool{}
	for _, d := range directives {
		tables[d.Table] = true
	}
	if !tables["c.n.t1"] || !tables["c.n.t2"] {
		t.Errorf("expected directives for both tables, got %v", tables)
	}
}

// ===========================================================================
// EvaluateRowFilters — Non-matching Pattern
// ===========================================================================

func TestEvaluateRowFilters_NonMatchingCatalogSkipped(t *testing.T) {
	policies := []models.Policy{
		rowFilterPolicy("p-1", "filter sales", 10, "sales", "*", "*", "region = 'us'"),
	}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("analytics", "ns", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for non-matching catalog, got %d", len(directives))
	}
}

// ===========================================================================
// EvaluateRowFilters — Disabled Policy
// ===========================================================================

func TestEvaluateRowFilters_DisabledPolicyIgnored(t *testing.T) {
	p := rowFilterPolicy("p-1", "disabled", 10, "*", "*", "*", "active = true")
	p.IsEnabled = false
	policies := []models.Policy{p}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for disabled policy, got %d", len(directives))
	}
}

// ===========================================================================
// EvaluateRowFilters — Principal Filtering
// ===========================================================================

func TestEvaluateRowFilters_PrincipalMismatch(t *testing.T) {
	p := rowFilterPolicy("p-1", "user-specific", 10, "*", "*", "*", "active = true")
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-1",
		UserID:   strPtr("other-user"),
	}}
	policies := []models.Policy{p}
	req := rfReq("u-1", nil, false, []models.TableRef{rfTable("c", "n", "t")})

	directives := EvaluateRowFilters(req, policies)

	if len(directives) != 0 {
		t.Fatalf("expected 0 directives for principal mismatch, got %d", len(directives))
	}
}

// ===========================================================================
// substituteVariables
// ===========================================================================

func TestSubstituteVariables_SQLInjectionPrevention(t *testing.T) {
	expr := "owner_id = ${user.id}"
	req := models.EvalRequest{
		UserID: "'; DROP TABLE users; --",
	}

	result := substituteVariables(expr, req)

	// Single quotes should be doubled, preventing injection.
	if !strings.Contains(result, "''") {
		t.Errorf("expected escaped single quotes, got %q", result)
	}
	// The value is wrapped in single quotes — the injected SQL is inside a
	// string literal and cannot execute.  Verify that the outer wrapping is
	// present (starts with owner_id = ' and ends with ').
	if !strings.HasPrefix(result, "owner_id = '") {
		t.Errorf("expected result to start with \"owner_id = '\", got %q", result)
	}
	if !strings.HasSuffix(result, "'") {
		t.Errorf("expected result to end with single quote, got %q", result)
	}
}

// ===========================================================================
// sqlEscapeString
// ===========================================================================

func TestSqlEscapeString_Basic(t *testing.T) {
	if sqlEscapeString("hello") != "'hello'" {
		t.Errorf("expected 'hello', got %q", sqlEscapeString("hello"))
	}
}

func TestSqlEscapeString_InternalQuotes(t *testing.T) {
	if sqlEscapeString("it's") != "'it''s'" {
		t.Errorf("expected 'it''s', got %q", sqlEscapeString("it's"))
	}
}

func TestSqlEscapeString_Empty(t *testing.T) {
	if sqlEscapeString("") != "''" {
		t.Errorf("expected '', got %q", sqlEscapeString(""))
	}
}
