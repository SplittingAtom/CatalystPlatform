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

	// Super admins always allowed — skip cache and evaluation.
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

	// Check cache for all requested tables.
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

	// Evaluate uncached tables.
	if len(uncachedTables) > 0 {
		policies, err := s.policies.GetEnabledPolicies(r.Context())
		if err != nil {
			writeError(w, http.StatusInternalServerError, "failed to load policies: "+err.Error())
			return
		}

		uncachedReq := models.EvalRequest{
			UserID:       req.UserID,
			UserGroups:   req.UserGroups,
			IsSuperAdmin: req.IsSuperAdmin,
			Tables:       uncachedTables,
		}
		evalResults := engine.Evaluate(uncachedReq, policies)

		for i, result := range evalResults {
			key := engine.CacheKey(req.UserID, req.UserGroups, uncachedTables[i].Identifier())
			s.cache.Set(key, result)
			cachedResults[uncachedTables[i].Identifier()] = result
		}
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

	writeJSON(w, http.StatusOK, models.EvalResponse{Results: results})
}
