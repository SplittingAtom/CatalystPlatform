package engine

import (
	"sort"

	"github.com/catalyst/shield/models"
)

// Evaluate runs policy evaluation for all requested tables.
// Logic:
//  1. Super admins are always allowed.
//  2. For each table, find matching policies by pattern and principal.
//  3. Sort matching policies by priority descending.
//  4. Deny-overrides: if any deny policy matches, deny the table.
//  5. If only allow policies match, allow.
//  6. If no policies match, default to allow.
func Evaluate(req models.EvalRequest, policies []models.Policy) []models.EvalResult {
	// Pre-filter to only access policies.
	accessPolicies := filterByType(policies, "access")

	results := make([]models.EvalResult, 0, len(req.Tables))

	for _, table := range req.Tables {
		tableID := table.Identifier()

		if req.IsSuperAdmin {
			results = append(results, models.EvalResult{
				Table:         tableID,
				Allowed:       true,
				MatchedPolicy: "super_admin",
			})
			continue
		}

		matching := findMatchingPolicies(req, table, accessPolicies)

		if len(matching) == 0 {
			results = append(results, models.EvalResult{
				Table:   tableID,
				Allowed: true,
			})
			continue
		}

		// Sort by priority descending (higher priority first).
		sort.Slice(matching, func(i, j int) bool {
			return matching[i].Priority > matching[j].Priority
		})

		result := models.EvalResult{
			Table:   tableID,
			Allowed: true,
		}

		for _, p := range matching {
			if p.Effect == "deny" {
				result.Allowed = false
				result.MatchedPolicy = p.ID
				result.DenialReason = "denied by policy: " + p.Name
				break
			}
		}

		if result.Allowed && len(matching) > 0 {
			result.MatchedPolicy = matching[0].ID
		}

		results = append(results, result)
	}

	return results
}

// filterByType returns policies of the given type.
func filterByType(policies []models.Policy, policyType string) []models.Policy {
	filtered := make([]models.Policy, 0, len(policies))
	for _, p := range policies {
		if p.PolicyType == policyType {
			filtered = append(filtered, p)
		}
	}
	return filtered
}

// FindMatchingPolicies returns policies that match both the table patterns
// and the requesting principal (user or group).
func FindMatchingPolicies(req models.EvalRequest, table models.TableRef, policies []models.Policy) []models.Policy {
	return findMatchingPolicies(req, table, policies)
}

// findMatchingPolicies returns policies that match both the table patterns
// and the requesting principal (user or group).
func findMatchingPolicies(req models.EvalRequest, table models.TableRef, policies []models.Policy) []models.Policy {
	var matched []models.Policy

	for _, p := range policies {
		if !p.IsEnabled {
			continue
		}

		if !MatchPattern(p.CatalogPattern, table.Catalog) {
			continue
		}
		if !MatchPattern(p.NamespacePattern, table.Namespace) {
			continue
		}
		if !MatchPattern(p.TablePattern, table.Table) {
			continue
		}

		if matchesPrincipal(req, p) {
			matched = append(matched, p)
		}
	}

	return matched
}

// matchesPrincipal checks whether the requesting user or any of their groups
// is listed as a principal on the policy. Policies with no principals match everyone.
func matchesPrincipal(req models.EvalRequest, policy models.Policy) bool {
	if len(policy.Principals) == 0 {
		return true
	}

	groupSet := make(map[string]struct{}, len(req.UserGroups))
	for _, g := range req.UserGroups {
		groupSet[g] = struct{}{}
	}

	for _, pr := range policy.Principals {
		if pr.UserID != nil && *pr.UserID == req.UserID {
			return true
		}
		if pr.GroupID != nil {
			if _, ok := groupSet[*pr.GroupID]; ok {
				return true
			}
		}
	}

	return false
}
