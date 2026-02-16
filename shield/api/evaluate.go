package api

import (
	"encoding/json"
	"net"
	"net/http"
	"time"

	"github.com/catalyst/shield/engine"
	"github.com/catalyst/shield/models"
)

func (s *Server) handleEvaluate(w http.ResponseWriter, r *http.Request) {
	var req models.EvalRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeError(w, http.StatusBadRequest, "invalid request body: "+err.Error())
		return
	}

	if req.UserID == "" {
		writeError(w, http.StatusBadRequest, "user_id is required")
		return
	}
	if len(req.Tables) == 0 {
		writeError(w, http.StatusBadRequest, "at least one table is required")
		return
	}

	// Super admins always allowed with no masking — skip cache and evaluation.
	if req.IsSuperAdmin {
		results := make([]models.EvalResult, 0, len(req.Tables))
		for _, table := range req.Tables {
			results = append(results, models.EvalResult{
				Table:         table.Identifier(),
				Allowed:       true,
				MatchedPolicy: "super_admin",
			})
		}
		writeJSON(w, http.StatusOK, models.EvalResponse{Results: results})
		return
	}

	// Check access cache for all requested tables.
	results := make([]models.EvalResult, 0, len(req.Tables))
	uncachedTables := make([]models.TableRef, 0)
	cachedResults := make(map[string]models.EvalResult)

	for _, table := range req.Tables {
		key := engine.CacheKey(req.UserID, req.UserGroups, table.Identifier())
		if result, ok := s.cache.Get(key); ok {
			cachedResults[table.Identifier()] = result
		} else {
			uncachedTables = append(uncachedTables, table)
		}
	}

	// Load policies once (shared between access and masking evaluation).
	var allPolicies []models.Policy
	needPolicies := len(uncachedTables) > 0

	// Check masking cache and find tables needing masking evaluation.
	var maskingUncachedTables []models.TableRef
	allMaskingDirectives := make([]models.MaskingDirective, 0)

	for _, table := range req.Tables {
		key := engine.CacheKey(req.UserID, req.UserGroups, table.Identifier())
		if directives, ok := s.maskingCache.Get(key); ok {
			allMaskingDirectives = append(allMaskingDirectives, directives...)
		} else {
			maskingUncachedTables = append(maskingUncachedTables, table)
			needPolicies = true
		}
	}

	// Check row filter cache and find tables needing row filter evaluation.
	// Row filter cache key includes user email and group names because
	// variable substitution depends on user identity.
	var rowFilterUncachedTables []models.TableRef
	allRowFilterDirectives := make([]models.RowFilterDirective, 0)

	for _, table := range req.Tables {
		key := engine.CacheKey(req.UserID, req.UserGroups, table.Identifier())
		if directives, ok := s.rowFilterCache.Get(key); ok {
			allRowFilterDirectives = append(allRowFilterDirectives, directives...)
		} else {
			rowFilterUncachedTables = append(rowFilterUncachedTables, table)
			needPolicies = true
		}
	}

	// Load policies if needed by either access or masking evaluation.
	if needPolicies {
		var err error
		allPolicies, err = s.policies.GetEnabledPolicies(r.Context())
		if err != nil {
			writeError(w, http.StatusInternalServerError, "failed to load policies: "+err.Error())
			return
		}
	}

	// Evaluate uncached access tables.
	if len(uncachedTables) > 0 {
		uncachedReq := models.EvalRequest{
			UserID:       req.UserID,
			UserGroups:   req.UserGroups,
			IsSuperAdmin: req.IsSuperAdmin,
			Tables:       uncachedTables,
		}
		evalResults := engine.Evaluate(uncachedReq, allPolicies)

		for i, result := range evalResults {
			key := engine.CacheKey(req.UserID, req.UserGroups, uncachedTables[i].Identifier())
			s.cache.Set(key, result)
			cachedResults[uncachedTables[i].Identifier()] = result
		}
	}

	// Evaluate uncached masking directives.
	if len(maskingUncachedTables) > 0 {
		maskingReq := models.EvalRequest{
			UserID:       req.UserID,
			UserGroups:   req.UserGroups,
			IsSuperAdmin: req.IsSuperAdmin,
			Tables:       maskingUncachedTables,
		}
		directives := engine.EvaluateMasking(maskingReq, allPolicies)

		// Group directives by table for caching.
		tableDirectives := make(map[string][]models.MaskingDirective)
		for _, d := range directives {
			tableDirectives[d.Table] = append(tableDirectives[d.Table], d)
		}

		// Cache per table (including empty results to avoid re-evaluation).
		for _, table := range maskingUncachedTables {
			key := engine.CacheKey(req.UserID, req.UserGroups, table.Identifier())
			td := tableDirectives[table.Identifier()]
			if td == nil {
				td = []models.MaskingDirective{}
			}
			s.maskingCache.Set(key, td)
		}

		allMaskingDirectives = append(allMaskingDirectives, directives...)
	}

	// Evaluate uncached row filter directives.
	if len(rowFilterUncachedTables) > 0 {
		rowFilterReq := models.EvalRequest{
			UserID:         req.UserID,
			UserGroups:     req.UserGroups,
			IsSuperAdmin:   req.IsSuperAdmin,
			Tables:         rowFilterUncachedTables,
			UserEmail:      req.UserEmail,
			UserGroupNames: req.UserGroupNames,
		}
		directives := engine.EvaluateRowFilters(rowFilterReq, allPolicies)

		// Group directives by table for caching.
		tableDirectives := make(map[string][]models.RowFilterDirective)
		for _, d := range directives {
			tableDirectives[d.Table] = append(tableDirectives[d.Table], d)
		}

		// Cache per table (including empty results to avoid re-evaluation).
		for _, table := range rowFilterUncachedTables {
			key := engine.CacheKey(req.UserID, req.UserGroups, table.Identifier())
			td := tableDirectives[table.Identifier()]
			if td == nil {
				td = []models.RowFilterDirective{}
			}
			s.rowFilterCache.Set(key, td)
		}

		allRowFilterDirectives = append(allRowFilterDirectives, directives...)
	}

	// Build results in original request order and write audit entries.
	clientIP := r.RemoteAddr
	if host, _, err := net.SplitHostPort(clientIP); err == nil {
		clientIP = host
	}
	now := time.Now().UTC()

	for _, table := range req.Tables {
		result := cachedResults[table.Identifier()]
		results = append(results, result)

		effect := "allow"
		if !result.Allowed {
			effect = "deny"
		}

		var policyID *string
		if result.MatchedPolicy != "" && result.MatchedPolicy != "super_admin" {
			id := result.MatchedPolicy
			policyID = &id
		}

		s.audit.Write(models.AuditEntry{
			PolicyID:        policyID,
			PolicyName:      result.MatchedPolicy,
			UserID:          req.UserID,
			TableIdentifier: table.Identifier(),
			Effect:          effect,
			Reason:          result.DenialReason,
			IPAddress:       clientIP,
			EvaluatedAt:     now,
		})
	}

	// Return masking directives only if non-empty.
	var maskingResult []models.MaskingDirective
	if len(allMaskingDirectives) > 0 {
		maskingResult = allMaskingDirectives
	}

	// Return row filter directives only if non-empty.
	var rowFilterResult []models.RowFilterDirective
	if len(allRowFilterDirectives) > 0 {
		rowFilterResult = allRowFilterDirectives
	}

	writeJSON(w, http.StatusOK, models.EvalResponse{
		Results:    results,
		Masking:    maskingResult,
		RowFilters: rowFilterResult,
	})
}
