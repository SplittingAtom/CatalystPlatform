package api

import (
	"net/http"
	"strconv"
)

func (s *Server) handleQueryAudit(w http.ResponseWriter, r *http.Request) {
	userID := r.URL.Query().Get("user_id")
	tableIdentifier := r.URL.Query().Get("table")

	limit := 100
	if v := r.URL.Query().Get("limit"); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 && n <= 1000 {
			limit = n
		}
	}

	offset := 0
	if v := r.URL.Query().Get("offset"); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n >= 0 {
			offset = n
		}
	}

	entries, total, err := s.audit.QueryAudit(r.Context(), userID, tableIdentifier, limit, offset)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "failed to query audit log: "+err.Error())
		return
	}

	writeJSON(w, http.StatusOK, map[string]interface{}{
		"entries": entries,
		"total":   total,
		"limit":   limit,
		"offset":  offset,
	})
}
