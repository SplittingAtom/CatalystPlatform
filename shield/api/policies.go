package api

import (
	"encoding/json"
	"net/http"

	"github.com/go-chi/chi/v5"

	"github.com/catalyst/shield/models"
)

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
	if create.CatalogPattern == "" {
		create.CatalogPattern = "*"
	}
	if create.NamespacePattern == "" {
		create.NamespacePattern = "*"
	}
	if create.TablePattern == "" {
		create.TablePattern = "*"
	}

	// Masking policy validation.
	if create.PolicyType == "masking" {
		if len(create.MaskingColumns) == 0 {
			writeError(w, http.StatusBadRequest, "masking_columns required for masking policies")
			return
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

	// Block policy_type changes — create a new policy instead.
	if update.PolicyType != nil {
		existing, err := s.policies.GetPolicy(r.Context(), id)
		if err != nil {
			writeError(w, http.StatusInternalServerError, "failed to get policy: "+err.Error())
			return
		}
		if existing == nil {
			writeError(w, http.StatusNotFound, "policy not found")
			return
		}
		if *update.PolicyType != existing.PolicyType {
			writeError(w, http.StatusBadRequest, "cannot change policy_type after creation; delete and recreate instead")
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

	// Force effect to 'allow' for masking policies.
	if update.Effect != nil {
		existing, lookupErr := s.policies.GetPolicy(r.Context(), id)
		if lookupErr == nil && existing != nil && existing.PolicyType == "masking" {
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
	w.WriteHeader(http.StatusNoContent)
}
