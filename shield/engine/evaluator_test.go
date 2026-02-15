package engine

import (
	"testing"

	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

func strP(s string) *string { return &s }

func accessPolicy(id, name, effect string, priority int, catalog, ns, table string) models.Policy {
	return models.Policy{
		ID:               id,
		Name:             name,
		PolicyType:       "access",
		CatalogPattern:   catalog,
		NamespacePattern: ns,
		TablePattern:     table,
		Effect:           effect,
		Priority:         priority,
		IsEnabled:        true,
	}
}

func evalReq(userID string, groups []string, superAdmin bool, tables []models.TableRef) models.EvalRequest {
	return models.EvalRequest{
		UserID:       userID,
		UserGroups:   groups,
		IsSuperAdmin: superAdmin,
		Tables:       tables,
	}
}

func tbl(catalog, ns, table string) models.TableRef {
	return models.TableRef{Catalog: catalog, Namespace: ns, Table: table}
}

// ===========================================================================
// Evaluate — Super Admin
// ===========================================================================

func TestEvaluate_SuperAdminAlwaysAllowed(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "block all", "deny", 100, "*", "*", "*"),
	}
	req := evalReq("admin", nil, true, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if len(results) != 1 {
		t.Fatalf("expected 1 result, got %d", len(results))
	}
	if !results[0].Allowed {
		t.Error("super admin should be allowed")
	}
	if results[0].MatchedPolicy != "super_admin" {
		t.Errorf("expected matched_policy 'super_admin', got %q", results[0].MatchedPolicy)
	}
}

func TestEvaluate_SuperAdminMultipleTables(t *testing.T) {
	req := evalReq("admin", nil, true, []models.TableRef{
		tbl("a", "b", "c"),
		tbl("x", "y", "z"),
	})

	results := Evaluate(req, nil)

	if len(results) != 2 {
		t.Fatalf("expected 2 results, got %d", len(results))
	}
	for i, r := range results {
		if !r.Allowed {
			t.Errorf("result[%d]: expected allowed", i)
		}
	}
}

// ===========================================================================
// Evaluate — No Matching Policies (Default Allow)
// ===========================================================================

func TestEvaluate_NoMatchingPoliciesDefaultsAllow(t *testing.T) {
	req := evalReq("u-1", []string{"g-1"}, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, nil)

	if len(results) != 1 {
		t.Fatalf("expected 1 result, got %d", len(results))
	}
	if !results[0].Allowed {
		t.Error("no policies should default to allow")
	}
	if results[0].MatchedPolicy != "" {
		t.Errorf("expected empty matched_policy, got %q", results[0].MatchedPolicy)
	}
}

func TestEvaluate_OnlyMaskingPoliciesDefaultsAllow(t *testing.T) {
	policies := []models.Policy{
		{
			ID:               "p-mask",
			PolicyType:       "masking",
			CatalogPattern:   "*",
			NamespacePattern: "*",
			TablePattern:     "*",
			Effect:           "allow",
			IsEnabled:        true,
			MaskingColumns:   []string{"email"},
			MaskingFunction:  "redact",
		},
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if !results[0].Allowed {
		t.Error("masking-only policies should not affect access (default allow)")
	}
}

// ===========================================================================
// Evaluate — Allow Policies
// ===========================================================================

func TestEvaluate_SingleAllowPolicy(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-1", "allow all", "allow", 10, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if !results[0].Allowed {
		t.Error("expected allowed")
	}
	if results[0].MatchedPolicy != "p-1" {
		t.Errorf("expected matched_policy 'p-1', got %q", results[0].MatchedPolicy)
	}
}

func TestEvaluate_AllowHighestPriorityRecorded(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-low", "low", "allow", 1, "*", "*", "*"),
		accessPolicy("p-high", "high", "allow", 100, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].MatchedPolicy != "p-high" {
		t.Errorf("expected highest priority 'p-high', got %q", results[0].MatchedPolicy)
	}
}

// ===========================================================================
// Evaluate — Deny Policies
// ===========================================================================

func TestEvaluate_SingleDenyPolicy(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "deny all", "deny", 10, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("expected denied")
	}
	if results[0].MatchedPolicy != "p-deny" {
		t.Errorf("expected matched_policy 'p-deny', got %q", results[0].MatchedPolicy)
	}
	if results[0].DenialReason != "denied by policy: deny all" {
		t.Errorf("unexpected denial reason: %q", results[0].DenialReason)
	}
}

func TestEvaluate_DenyOverridesAllow(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-allow", "allow", "allow", 100, "*", "*", "*"),
		accessPolicy("p-deny", "deny", "deny", 1, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("deny should override allow regardless of priority")
	}
	if results[0].MatchedPolicy != "p-deny" {
		t.Errorf("expected deny policy id, got %q", results[0].MatchedPolicy)
	}
}

func TestEvaluate_DenyWinsEvenWithLowPriority(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-allow-high", "allow high", "allow", 1000, "*", "*", "*"),
		accessPolicy("p-deny-low", "deny low", "deny", 1, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("deny should win even with low priority")
	}
}

func TestEvaluate_MultipleDenyPoliciesFirstSorted(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny-low", "deny low", "deny", 1, "*", "*", "*"),
		accessPolicy("p-deny-high", "deny high", "deny", 100, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	// Highest priority deny should be the matched policy.
	if results[0].MatchedPolicy != "p-deny-high" {
		t.Errorf("expected highest-priority deny 'p-deny-high', got %q", results[0].MatchedPolicy)
	}
}

// ===========================================================================
// Evaluate — Multiple Tables
// ===========================================================================

func TestEvaluate_MixedResultsAcrossTables(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny-secret", "deny secrets", "deny", 100, "secrets", "*", "*"),
		accessPolicy("p-allow-all", "allow all", "allow", 1, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("public", "ns", "t"),
		tbl("secrets", "ns", "t"),
	})

	results := Evaluate(req, policies)

	if len(results) != 2 {
		t.Fatalf("expected 2 results, got %d", len(results))
	}
	if !results[0].Allowed {
		t.Error("public table should be allowed")
	}
	if results[1].Allowed {
		t.Error("secrets table should be denied")
	}
}

func TestEvaluate_PreservesTableOrder(t *testing.T) {
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("z", "z", "z"),
		tbl("a", "a", "a"),
		tbl("m", "m", "m"),
	})

	results := Evaluate(req, nil)

	expected := []string{"z.z.z", "a.a.a", "m.m.m"}
	for i, r := range results {
		if r.Table != expected[i] {
			t.Errorf("result[%d]: expected %q, got %q", i, expected[i], r.Table)
		}
	}
}

// ===========================================================================
// Evaluate — Pattern Matching
// ===========================================================================

func TestEvaluate_CatalogPatternFilters(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "deny sales", "deny", 10, "sales", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("sales", "ns", "t"),
		tbl("analytics", "ns", "t"),
	})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("sales table should be denied")
	}
	if !results[1].Allowed {
		t.Error("analytics table should be allowed (no matching policy)")
	}
}

func TestEvaluate_NamespacePatternFilters(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "deny raw", "deny", 10, "*", "raw_*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("c", "raw_data", "t"),
		tbl("c", "cleaned", "t"),
	})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("raw_data namespace should be denied")
	}
	if !results[1].Allowed {
		t.Error("cleaned namespace should be allowed")
	}
}

func TestEvaluate_TablePatternFilters(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "deny pii", "deny", 10, "*", "*", "pii_*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("c", "n", "pii_users"),
		tbl("c", "n", "events"),
	})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("pii_users should be denied")
	}
	if !results[1].Allowed {
		t.Error("events should be allowed")
	}
}

// ===========================================================================
// Evaluate — Disabled Policies
// ===========================================================================

func TestEvaluate_DisabledPolicyIgnored(t *testing.T) {
	p := accessPolicy("p-deny", "deny", "deny", 100, "*", "*", "*")
	p.IsEnabled = false
	policies := []models.Policy{p}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if !results[0].Allowed {
		t.Error("disabled deny policy should be ignored, default to allow")
	}
}

// ===========================================================================
// Evaluate — Principal Matching
// ===========================================================================

func TestEvaluate_NoPrincipalsMatchesEveryone(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-deny", "deny all", "deny", 10, "*", "*", "*"),
	}
	req := evalReq("random-user", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("policy with no principals should match everyone")
	}
}

func TestEvaluate_UserPrincipalMatch(t *testing.T) {
	p := accessPolicy("p-deny", "deny user", "deny", 10, "*", "*", "*")
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-deny",
		UserID:   strP("u-1"),
	}}
	policies := []models.Policy{p}

	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})
	results := Evaluate(req, policies)
	if results[0].Allowed {
		t.Error("user u-1 should match the principal and be denied")
	}
}

func TestEvaluate_UserPrincipalNoMatch(t *testing.T) {
	p := accessPolicy("p-deny", "deny user", "deny", 10, "*", "*", "*")
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-deny",
		UserID:   strP("u-other"),
	}}
	policies := []models.Policy{p}

	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})
	results := Evaluate(req, policies)
	if !results[0].Allowed {
		t.Error("user u-1 should NOT match principal for u-other, default allow")
	}
}

func TestEvaluate_GroupPrincipalMatch(t *testing.T) {
	p := accessPolicy("p-deny", "deny group", "deny", 10, "*", "*", "*")
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-deny",
		GroupID:  strP("g-eng"),
	}}
	policies := []models.Policy{p}

	req := evalReq("u-1", []string{"g-eng", "g-ops"}, false, []models.TableRef{tbl("c", "n", "t")})
	results := Evaluate(req, policies)
	if results[0].Allowed {
		t.Error("user in g-eng should match the group principal and be denied")
	}
}

func TestEvaluate_GroupPrincipalNoMatch(t *testing.T) {
	p := accessPolicy("p-deny", "deny group", "deny", 10, "*", "*", "*")
	p.Principals = []models.Principal{{
		ID:       1,
		PolicyID: "p-deny",
		GroupID:  strP("g-security"),
	}}
	policies := []models.Policy{p}

	req := evalReq("u-1", []string{"g-eng"}, false, []models.TableRef{tbl("c", "n", "t")})
	results := Evaluate(req, policies)
	if !results[0].Allowed {
		t.Error("user not in g-security should not be denied")
	}
}

func TestEvaluate_MixedPrincipalUserMatchOverGroup(t *testing.T) {
	p := accessPolicy("p-deny", "deny specific", "deny", 10, "*", "*", "*")
	p.Principals = []models.Principal{
		{ID: 1, PolicyID: "p-deny", UserID: strP("u-1")},
		{ID: 2, PolicyID: "p-deny", GroupID: strP("g-other")},
	}
	policies := []models.Policy{p}

	req := evalReq("u-1", []string{"g-eng"}, false, []models.TableRef{tbl("c", "n", "t")})
	results := Evaluate(req, policies)
	if results[0].Allowed {
		t.Error("user ID match should cause deny even though group doesn't match")
	}
}

// ===========================================================================
// Evaluate — Empty Tables
// ===========================================================================

func TestEvaluate_EmptyTablesReturnsEmpty(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-1", "deny", "deny", 10, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, nil)

	results := Evaluate(req, policies)

	if len(results) != 0 {
		t.Fatalf("expected 0 results for no tables, got %d", len(results))
	}
}

// ===========================================================================
// Evaluate — Complex Scenarios
// ===========================================================================

func TestEvaluate_AllowWithSpecificDenyForOneTable(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-allow", "allow", "allow", 1, "*", "*", "*"),
		accessPolicy("p-deny-secret", "deny secrets", "deny", 100, "secrets", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{
		tbl("public", "ns", "users"),
		tbl("secrets", "ns", "keys"),
		tbl("analytics", "ns", "events"),
	})

	results := Evaluate(req, policies)

	if !results[0].Allowed {
		t.Error("public.ns.users should be allowed")
	}
	if results[1].Allowed {
		t.Error("secrets.ns.keys should be denied")
	}
	if !results[2].Allowed {
		t.Error("analytics.ns.events should be allowed")
	}
}

func TestEvaluate_SamePriorityDenyAndAllowDenyWins(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-allow", "allow", "allow", 50, "*", "*", "*"),
		accessPolicy("p-deny", "deny", "deny", 50, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, []models.TableRef{tbl("c", "n", "t")})

	results := Evaluate(req, policies)

	if results[0].Allowed {
		t.Error("deny should override allow even at same priority")
	}
}

// ===========================================================================
// filterByType
// ===========================================================================

func TestFilterByType_ReturnsOnlyMatchingType(t *testing.T) {
	policies := []models.Policy{
		{ID: "a1", PolicyType: "access"},
		{ID: "m1", PolicyType: "masking"},
		{ID: "a2", PolicyType: "access"},
		{ID: "m2", PolicyType: "masking"},
	}

	access := filterByType(policies, "access")
	if len(access) != 2 {
		t.Fatalf("expected 2 access policies, got %d", len(access))
	}
	if access[0].ID != "a1" || access[1].ID != "a2" {
		t.Error("wrong access policies returned")
	}

	masking := filterByType(policies, "masking")
	if len(masking) != 2 {
		t.Fatalf("expected 2 masking policies, got %d", len(masking))
	}
}

func TestFilterByType_EmptyInput(t *testing.T) {
	result := filterByType(nil, "access")
	if len(result) != 0 {
		t.Fatalf("expected 0 results for nil input, got %d", len(result))
	}
}

func TestFilterByType_NoMatches(t *testing.T) {
	policies := []models.Policy{
		{ID: "m1", PolicyType: "masking"},
	}
	result := filterByType(policies, "access")
	if len(result) != 0 {
		t.Fatalf("expected 0 results, got %d", len(result))
	}
}

// ===========================================================================
// FindMatchingPolicies (public wrapper)
// ===========================================================================

func TestFindMatchingPolicies_BasicMatch(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-1", "match", "allow", 10, "*", "*", "*"),
	}
	req := evalReq("u-1", nil, false, nil)

	matched := FindMatchingPolicies(req, tbl("c", "n", "t"), policies)

	if len(matched) != 1 {
		t.Fatalf("expected 1 match, got %d", len(matched))
	}
}

func TestFindMatchingPolicies_DisabledSkipped(t *testing.T) {
	p := accessPolicy("p-1", "disabled", "allow", 10, "*", "*", "*")
	p.IsEnabled = false
	policies := []models.Policy{p}
	req := evalReq("u-1", nil, false, nil)

	matched := FindMatchingPolicies(req, tbl("c", "n", "t"), policies)

	if len(matched) != 0 {
		t.Fatalf("expected 0 matches for disabled policy, got %d", len(matched))
	}
}

func TestFindMatchingPolicies_CatalogMismatch(t *testing.T) {
	policies := []models.Policy{
		accessPolicy("p-1", "sales only", "allow", 10, "sales", "*", "*"),
	}
	req := evalReq("u-1", nil, false, nil)

	matched := FindMatchingPolicies(req, tbl("analytics", "ns", "t"), policies)

	if len(matched) != 0 {
		t.Fatalf("expected 0 matches, got %d", len(matched))
	}
}

func TestFindMatchingPolicies_PrincipalFiltering(t *testing.T) {
	p := accessPolicy("p-1", "user-specific", "allow", 10, "*", "*", "*")
	p.Principals = []models.Principal{{
		ID: 1, PolicyID: "p-1", UserID: strP("u-other"),
	}}
	policies := []models.Policy{p}
	req := evalReq("u-1", nil, false, nil)

	matched := FindMatchingPolicies(req, tbl("c", "n", "t"), policies)

	if len(matched) != 0 {
		t.Fatalf("expected 0 matches (principal mismatch), got %d", len(matched))
	}
}

// ===========================================================================
// matchesPrincipal
// ===========================================================================

func TestMatchesPrincipal_NoPrincipalsMatchesAll(t *testing.T) {
	req := evalReq("u-1", nil, false, nil)
	policy := models.Policy{}

	if !matchesPrincipal(req, policy) {
		t.Error("empty principals should match everyone")
	}
}

func TestMatchesPrincipal_UserIDMatch(t *testing.T) {
	req := evalReq("u-1", nil, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{{UserID: strP("u-1")}},
	}

	if !matchesPrincipal(req, policy) {
		t.Error("matching user ID should return true")
	}
}

func TestMatchesPrincipal_UserIDNoMatch(t *testing.T) {
	req := evalReq("u-1", nil, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{{UserID: strP("u-2")}},
	}

	if matchesPrincipal(req, policy) {
		t.Error("non-matching user ID should return false")
	}
}

func TestMatchesPrincipal_GroupIDMatch(t *testing.T) {
	req := evalReq("u-1", []string{"g-eng", "g-ops"}, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{{GroupID: strP("g-ops")}},
	}

	if !matchesPrincipal(req, policy) {
		t.Error("matching group should return true")
	}
}

func TestMatchesPrincipal_GroupIDNoMatch(t *testing.T) {
	req := evalReq("u-1", []string{"g-eng"}, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{{GroupID: strP("g-security")}},
	}

	if matchesPrincipal(req, policy) {
		t.Error("non-matching group should return false")
	}
}

func TestMatchesPrincipal_MultiPrincipalsOneMatch(t *testing.T) {
	req := evalReq("u-1", []string{"g-eng"}, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{
			{UserID: strP("u-other")},
			{GroupID: strP("g-security")},
			{GroupID: strP("g-eng")}, // This one matches
		},
	}

	if !matchesPrincipal(req, policy) {
		t.Error("should match when any principal matches")
	}
}

func TestMatchesPrincipal_NilUserAndGroupFields(t *testing.T) {
	req := evalReq("u-1", []string{"g-eng"}, false, nil)
	policy := models.Policy{
		Principals: []models.Principal{
			{ID: 1}, // Neither UserID nor GroupID set
		},
	}

	if matchesPrincipal(req, policy) {
		t.Error("principal with nil user and group should not match")
	}
}
