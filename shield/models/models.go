package models

import "time"

// Policy represents a data access policy with pattern-based matching.
type Policy struct {
	ID               string      `json:"id"`
	Name             string      `json:"name"`
	Description      string      `json:"description,omitempty"`
	PolicyType       string      `json:"policy_type"`
	CatalogPattern   string      `json:"catalog_pattern"`
	NamespacePattern string      `json:"namespace_pattern"`
	TablePattern     string      `json:"table_pattern"`
	Effect           string      `json:"effect"`
	Priority         int         `json:"priority"`
	IsEnabled        bool        `json:"is_enabled"`
	Principals       []Principal `json:"principals,omitempty"`

	// Column masking fields (Phase 2)
	MaskingColumns  []string               `json:"masking_columns"`
	MaskingFunction string                 `json:"masking_function,omitempty"`
	MaskingConfig   map[string]interface{} `json:"masking_config"`

	// Row filtering (Phase 3)
	FilterExpression string `json:"filter_expression,omitempty"`

	CreatedBy *string   `json:"created_by,omitempty"`
	UpdatedBy *string   `json:"updated_by,omitempty"`
	CreatedAt time.Time `json:"created_at"`
	UpdatedAt time.Time `json:"updated_at"`
}

// Principal binds a policy to a user or group.
type Principal struct {
	ID       int     `json:"id"`
	PolicyID string  `json:"policy_id"`
	GroupID  *string `json:"group_id,omitempty"`
	UserID   *string `json:"user_id,omitempty"`
}

// TableRef identifies a fully-qualified table (catalog.namespace.table).
type TableRef struct {
	Catalog   string `json:"catalog"`
	Namespace string `json:"namespace"`
	Table     string `json:"table"`
}

// Identifier returns the dot-separated table identifier.
func (t TableRef) Identifier() string {
	return t.Catalog + "." + t.Namespace + "." + t.Table
}

// EvalRequest is the input to the policy evaluation endpoint.
type EvalRequest struct {
	UserID         string     `json:"user_id"`
	UserGroups     []string   `json:"user_groups"`
	IsSuperAdmin   bool       `json:"is_super_admin"`
	Tables         []TableRef `json:"tables"`
	UserEmail      string     `json:"user_email,omitempty"`
	UserGroupNames []string   `json:"user_group_names,omitempty"`
}

// EvalResult is the evaluation outcome for a single table.
type EvalResult struct {
	Table         string `json:"table"`
	Allowed       bool   `json:"allowed"`
	MatchedPolicy string `json:"matched_policy,omitempty"`
	DenialReason  string `json:"denial_reason,omitempty"`
}

// MaskingDirective describes how to mask a specific column in query results.
type MaskingDirective struct {
	Table         string                 `json:"table"`
	Column        string                 `json:"column"`
	Function      string                 `json:"function"`
	Config        map[string]interface{} `json:"config"`
	MatchedPolicy string                 `json:"matched_policy"`
}

// RowFilterDirective describes a row-level filter to apply before query execution.
type RowFilterDirective struct {
	Table         string `json:"table"`
	Expression    string `json:"expression"`
	MatchedPolicy string `json:"matched_policy"`
}

// EvalResponse wraps the list of evaluation results.
type EvalResponse struct {
	Results    []EvalResult         `json:"results"`
	Masking    []MaskingDirective   `json:"masking,omitempty"`
	RowFilters []RowFilterDirective `json:"row_filters,omitempty"`
}

// PolicyCreate is the request body for creating a new policy.
type PolicyCreate struct {
	Name             string   `json:"name"`
	Description      string   `json:"description,omitempty"`
	PolicyType       string   `json:"policy_type"`
	CatalogPattern   string   `json:"catalog_pattern"`
	NamespacePattern string   `json:"namespace_pattern"`
	TablePattern     string   `json:"table_pattern"`
	Effect           string   `json:"effect"`
	Priority         int      `json:"priority"`
	IsEnabled        bool     `json:"is_enabled"`
	GroupIDs         []string `json:"group_ids,omitempty"`
	UserIDs          []string `json:"user_ids,omitempty"`

	// Column masking fields
	MaskingColumns  []string               `json:"masking_columns,omitempty"`
	MaskingFunction string                 `json:"masking_function,omitempty"`
	MaskingConfig   map[string]interface{} `json:"masking_config,omitempty"`

	// Row filter fields
	FilterExpression string `json:"filter_expression,omitempty"`
}

// PolicyUpdate is the request body for partially updating a policy.
type PolicyUpdate struct {
	Name             *string  `json:"name,omitempty"`
	Description      *string  `json:"description,omitempty"`
	PolicyType       *string  `json:"policy_type,omitempty"` // Validated: cannot change after creation
	CatalogPattern   *string  `json:"catalog_pattern,omitempty"`
	NamespacePattern *string  `json:"namespace_pattern,omitempty"`
	TablePattern     *string  `json:"table_pattern,omitempty"`
	Effect           *string  `json:"effect,omitempty"`
	Priority         *int     `json:"priority,omitempty"`
	IsEnabled        *bool    `json:"is_enabled,omitempty"`
	GroupIDs         []string `json:"group_ids,omitempty"`
	UserIDs          []string `json:"user_ids,omitempty"`

	// Column masking fields
	MaskingColumns  []string                `json:"masking_columns,omitempty"`
	MaskingFunction *string                 `json:"masking_function,omitempty"`
	MaskingConfig   map[string]interface{}  `json:"masking_config,omitempty"`

	// Row filter fields
	FilterExpression *string `json:"filter_expression,omitempty"`
}

// AuditEntry records a single policy evaluation decision.
type AuditEntry struct {
	ID              int64     `json:"id"`
	PolicyID        *string   `json:"policy_id,omitempty"`
	PolicyName      string    `json:"policy_name,omitempty"`
	UserID          string    `json:"user_id"`
	UserEmail       string    `json:"user_email,omitempty"`
	TableIdentifier string    `json:"table_identifier"`
	Effect          string    `json:"effect"`
	Reason          string    `json:"reason,omitempty"`
	IPAddress       string    `json:"ip_address,omitempty"`
	EvaluatedAt     time.Time `json:"evaluated_at"`
}
