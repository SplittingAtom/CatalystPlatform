package engine

import (
	"sort"
	"strings"

	"github.com/catalyst/shield/models"
)

// EvaluateMasking returns masking directives for the requested tables.
// Super admins see unmasked data (no directives returned).
// For each table, matching masking policies are found and sorted by priority.
// For each column, the highest-priority policy wins.
func EvaluateMasking(req models.EvalRequest, policies []models.Policy) []models.MaskingDirective {
	if req.IsSuperAdmin {
		return nil
	}

	maskingPolicies := filterByType(policies, "masking")
	if len(maskingPolicies) == 0 {
		return nil
	}

	var directives []models.MaskingDirective

	for _, table := range req.Tables {
		tableID := table.Identifier()

		matching := findMatchingPolicies(req, table, maskingPolicies)
		if len(matching) == 0 {
			continue
		}

		// Sort by priority descending (higher priority first).
		sort.Slice(matching, func(i, j int) bool {
			return matching[i].Priority > matching[j].Priority
		})

		// For each column, highest-priority policy wins.
		columnWinner := make(map[string]models.Policy)
		for _, p := range matching {
			for _, col := range p.MaskingColumns {
				colLower := strings.ToLower(col)
				if _, exists := columnWinner[colLower]; !exists {
					columnWinner[colLower] = p
				}
			}
		}

		for col, policy := range columnWinner {
			config := policy.MaskingConfig
			if config == nil {
				config = map[string]interface{}{}
			}
			directives = append(directives, models.MaskingDirective{
				Table:         tableID,
				Column:        col,
				Function:      policy.MaskingFunction,
				Config:        config,
				MatchedPolicy: policy.ID,
			})
		}
	}

	return directives
}
