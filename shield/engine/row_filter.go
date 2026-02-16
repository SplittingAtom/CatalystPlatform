package engine

import (
	"fmt"
	"sort"
	"strings"

	"github.com/catalyst/shield/models"
)

// EvaluateRowFilters returns row-filter directives for the requested tables.
// Super admins see all rows (no filters returned).
// For each table, the highest-priority matching row_filter policy wins.
// Variable substitution (${user.id}, ${user.email}, ${user.groups}) is applied
// to the filter expression so callers receive ready-to-use SQL.
func EvaluateRowFilters(req models.EvalRequest, policies []models.Policy) []models.RowFilterDirective {
	if req.IsSuperAdmin {
		return nil
	}

	rowFilterPolicies := filterByType(policies, "row_filter")
	if len(rowFilterPolicies) == 0 {
		return nil
	}

	var directives []models.RowFilterDirective

	for _, table := range req.Tables {
		tableID := table.Identifier()

		matching := findMatchingPolicies(req, table, rowFilterPolicies)
		if len(matching) == 0 {
			continue
		}

		// Sort by priority descending (higher priority first).
		sort.Slice(matching, func(i, j int) bool {
			return matching[i].Priority > matching[j].Priority
		})

		// Highest-priority policy wins per table.
		winner := matching[0]
		expression := substituteVariables(winner.FilterExpression, req)

		directives = append(directives, models.RowFilterDirective{
			Table:         tableID,
			Expression:    expression,
			MatchedPolicy: winner.ID,
		})
	}

	return directives
}

// substituteVariables replaces ${user.id}, ${user.email}, and ${user.groups}
// placeholders with SQL-escaped values from the evaluation request.
func substituteVariables(expression string, req models.EvalRequest) string {
	result := expression

	result = strings.ReplaceAll(result, "${user.id}", sqlEscapeString(req.UserID))
	result = strings.ReplaceAll(result, "${user.email}", sqlEscapeString(req.UserEmail))

	// ${user.groups} becomes a SQL IN-list: ('group1','group2')
	if len(req.UserGroupNames) > 0 {
		escaped := make([]string, len(req.UserGroupNames))
		for i, g := range req.UserGroupNames {
			escaped[i] = sqlEscapeString(g)
		}
		groupList := "(" + strings.Join(escaped, ",") + ")"
		result = strings.ReplaceAll(result, "${user.groups}", groupList)
	} else {
		// Empty group list that matches nothing.
		result = strings.ReplaceAll(result, "${user.groups}", "('')")
	}

	return result
}

// sqlEscapeString wraps a value in single quotes and escapes internal
// single quotes by doubling them, preventing SQL injection.
func sqlEscapeString(s string) string {
	escaped := strings.ReplaceAll(s, "'", "''")
	return fmt.Sprintf("'%s'", escaped)
}
