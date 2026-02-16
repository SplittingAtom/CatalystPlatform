package api

import (
	"encoding/json"
	"fmt"
	"net/http"
	"regexp"

	"github.com/go-chi/chi/v5"

	"github.com/catalyst/shield/engine"
	"github.com/catalyst/shield/models"
)

// validColumnName allows alphanumeric, underscores, and dots (for qualified names).
var validColumnName = regexp.MustCompile(`^[a-zA-Z_][a-zA-Z0-9_.]*$`)

func (s *Server) handleListPolicies(w http.ResponseWriter, r *http.Request) {
	policies, err := s.policies.ListPolicies(r.Context())
	if err != nil {
		writeError(w, http.StatusInternalServerError, "failed to list policies: "+err.Error())
		return
	}
	writeJSON(w, http.StatusOK, policies)
}

func (s *Server) handleGetPolicy(w http.ResponseWriter, r *http.Request) {
	id := chi.URLParam(r, "id")

	policy, err := s.policies.GetPolicy(r.Context(), id)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "failed to get policy: "+err.Error())
		return
	}
	if policy == nil {
		writeError(w, http.StatusNotFound, "policy not found")
		return
	}

	writeJSON(w, http.StatusOK, policy)
}

func (s *Server) handleCreatePolicy(w http.ResponseWriter, r *http.Request) {
	var create models.PolicyCreate
	if err := json.NewDecoder(r.Body).Decode(&create); err != nil {
		writeError(w, http.StatusBadRequest, "invalid request body: "+err.Error())
		return
	}

	if create.Name == "" {
		writeError(w, http.StatusBadRequest, "name is required")
		return
	}
	if create.PolicyType == "" {
		writeError(w, http.StatusBadRequest, "policy_type is required")
		return
	}
	if create.Effect != "allow" && create.Effect != "deny" {
		writeError(w, http.StatusBadRequest, "effect must be 'allow' or 'deny'")
		return
	}
	if create.Priority < 0 || create.Priority > 1000000 {
		writeError(w, http.StatusBadRequest, "priority must be between 0 and 1000000")
		return
	}
	if create.CatalogPattern == "" {
		create.CatalogPattern = "*"
	}
	if create.NamespacePattern == "" {
		create.NamespacePattern = "*"
	}
	if create.TablePattern == "" {
		create.TablePattern = "*"
	}

	// Row filter policy validation.
	if create.PolicyType == "row_filter" {
		if errMsg := engine.ValidateFilterExpression(create.FilterExpression); errMsg != "" {
			writeError(w, http.StatusBadRequest, errMsg)
			return
		}
		// Force effect to 'allow' for row filter policies (they restrict rows, not access).
		create.Effect = "allow"
	}

	// Masking policy validation.
	if create.PolicyType == "masking" {
		if len(create.MaskingColumns) == 0 {
			writeError(w, http.StatusBadRequest, "masking_columns required for masking policies")
			return
		}
		if len(create.MaskingColumns) > 100 {
			writeError(w, http.StatusBadRequest, "too many masking columns (max 100)")
			return
		}
		for _, col := range create.MaskingColumns {
			if len(col) == 0 || len(col) > 255 {
				writeError(w, http.StatusBadRequest, "masking column name must be 1-255 characters")
				return
			}
			if !validColumnName.MatchString(col) {
				writeError(w, http.StatusBadRequest, fmt.Sprintf("invalid masking column name: %s", col))
				return
			}
		}
		validFunctions := map[string]bool{"redact": true, "hash": true, "nullify": true, "partial": true}
		if !validFunctions[create.MaskingFunction] {
			writeError(w, http.StatusBadRequest, "masking_function must be one of: redact, hash, nullify, partial")
			return
		}
		// Force effect to 'allow' for masking policies (they don't block access).
		create.Effect = "allow"
	}

	createdBy := UserIDFromContext(r.Context())
	policy, err := s.policies.CreatePolicy(r.Context(), create, createdBy)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "failed to create policy: "+err.Error())
		return
	}

	s.cache.Invalidate()
	s.maskingCache.Invalidate()
	s.rowFilterCache.Invalidate()
	writeJSON(w, http.StatusCreated, policy)
}

func (s *Server) handleUpdatePolicy(w http.ResponseWriter, r *http.Request) {
	id := chi.URLParam(r, "id")

	var update models.PolicyUpdate
	if err := json.NewDecoder(r.Body).Decode(&update); err != nil {
		writeError(w, http.StatusBadRequest, "invalid request body: "+err.Error())
		return
	}

	if update.Effect != nil && *update.Effect != "allow" && *update.Effect != "deny" {
		writeError(w, http.StatusBadRequest, "effect must be 'allow' or 'deny'")
		return
	}
	if update.Priority != nil && (*update.Priority < 0 || *update.Priority > 1000000) {
		writeError(w, http.StatusBadRequest, "priority must be between 0 and 1000000")
		return
	}

	// Validate masking column names if provided.
	if update.MaskingColumns != nil {
		if len(update.MaskingColumns) > 100 {
			writeError(w, http.StatusBadRequest, "too many masking columns (max 100)")
			return
		}
		for _, col := range update.MaskingColumns {
			if len(col) == 0 || len(col) > 255 {
				writeError(w, http.StatusBadRequest, "masking column name must be 1-255 characters")
				return
			}
			if !validColumnName.MatchString(col) {
				writeError(w, http.StatusBadRequest, fmt.Sprintf("invalid masking column name: %s", col))
				return
			}
		}
	}

	// Validate filter expression if provided.
	if update.FilterExpression != nil {
		if errMsg := engine.ValidateFilterExpression(*update.FilterExpression); errMsg != "" {
			writeError(w, http.StatusBadRequest, errMsg)
			return
		}
	}

	// Validate masking fields if provided.
	if update.MaskingFunction != nil {
		validFunctions := map[string]bool{"redact": true, "hash": true, "nullify": true, "partial": true}
		if !validFunctions[*update.MaskingFunction] {
			writeError(w, http.StatusBadRequest, "masking_function must be one of: redact, hash, nullify, partial")
			return
		}
	}

	// Fetch existing policy once for policy_type and effect validation.
	if update.PolicyType != nil || update.Effect != nil {
		existing, err := s.policies.GetPolicy(r.Context(), id)
		if err != nil {
			writeError(w, http.StatusInternalServerError, "failed to get policy: "+err.Error())
			return
		}
		if existing == nil {
			writeError(w, http.StatusNotFound, "policy not found")
			return
		}
		// Block policy_type changes — create a new policy instead.
		if update.PolicyType != nil && *update.PolicyType != existing.PolicyType {
			writeError(w, http.StatusBadRequest, "cannot change policy_type after creation; delete and recreate instead")
			return
		}
		// Force effect to 'allow' for masking and row_filter policies.
		if update.Effect != nil && (existing.PolicyType == "masking" || existing.PolicyType == "row_filter") {
			allow := "allow"
			update.Effect = &allow
		}
	}

	updatedBy := UserIDFromContext(r.Context())
	policy, err := s.policies.UpdatePolicy(r.Context(), id, update, updatedBy)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "failed to update policy: "+err.Error())
		return
	}
	if policy == nil {
		writeError(w, http.StatusNotFound, "policy not found")
		return
	}

	s.cache.Invalidate()
	s.maskingCache.Invalidate()
	s.rowFilterCache.Invalidate()
	writeJSON(w, http.StatusOK, policy)
}

func (s *Server) handleDeletePolicy(w http.ResponseWriter, r *http.Request) {
	id := chi.URLParam(r, "id")

	if err := s.policies.DeletePolicy(r.Context(), id); err != nil {
		writeError(w, http.StatusInternalServerError, "failed to delete policy: "+err.Error())
		return
	}

	s.cache.Invalidate()
	s.maskingCache.Invalidate()
	s.rowFilterCache.Invalidate()
	w.WriteHeader(http.StatusNoContent)
}
