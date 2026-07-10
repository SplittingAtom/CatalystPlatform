package store

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/catalyst/shield/models"
)

// txTimeout is the maximum duration for a policy CRUD transaction.
const txTimeout = 10 * time.Second

// PolicyStore provides CRUD operations for policies backed by PostgreSQL.
type PolicyStore struct {
	pool *pgxpool.Pool
}

// NewPolicyStore creates a new PolicyStore.
func NewPolicyStore(pool *pgxpool.Pool) *PolicyStore {
	return &PolicyStore{pool: pool}
}

// ListPolicies returns all policies with their principals.
func (s *PolicyStore) ListPolicies(ctx context.Context) ([]models.Policy, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT id, name, COALESCE(description, ''), policy_type, catalog_pattern,
		       namespace_pattern, table_pattern, effect, priority,
		       is_enabled, created_by, updated_by, created_at, updated_at,
		       masking_columns, COALESCE(masking_function, ''), masking_config,
		       COALESCE(filter_expression, '')
		FROM data_policies
		ORDER BY priority DESC, name
	`)
	if err != nil {
		return nil, fmt.Errorf("querying policies: %w", err)
	}
	defer rows.Close()

	policies, err := scanPolicies(rows)
	if err != nil {
		return nil, err
	}

	return s.attachPrincipals(ctx, policies)
}

// GetPolicy returns a single policy by ID with principals.
func (s *PolicyStore) GetPolicy(ctx context.Context, id string) (*models.Policy, error) {
	row := s.pool.QueryRow(ctx, `
		SELECT id, name, COALESCE(description, ''), policy_type, catalog_pattern,
		       namespace_pattern, table_pattern, effect, priority,
		       is_enabled, created_by, updated_by, created_at, updated_at,
		       masking_columns, COALESCE(masking_function, ''), masking_config,
		       COALESCE(filter_expression, '')
		FROM data_policies
		WHERE id = $1
	`, id)

	var p models.Policy
	var maskingConfigJSON []byte
	err := row.Scan(
		&p.ID, &p.Name, &p.Description, &p.PolicyType,
		&p.CatalogPattern, &p.NamespacePattern, &p.TablePattern,
		&p.Effect, &p.Priority, &p.IsEnabled,
		&p.CreatedBy, &p.UpdatedBy, &p.CreatedAt, &p.UpdatedAt,
		&p.MaskingColumns, &p.MaskingFunction, &maskingConfigJSON,
		&p.FilterExpression,
	)
	if err != nil {
		if err == pgx.ErrNoRows {
			return nil, nil
		}
		return nil, fmt.Errorf("querying policy %s: %w", id, err)
	}
	if maskingConfigJSON != nil {
		if uerr := json.Unmarshal(maskingConfigJSON, &p.MaskingConfig); uerr != nil {
			p.MaskingConfig = map[string]interface{}{}
		}
	}
	if p.MaskingColumns == nil {
		p.MaskingColumns = []string{}
	}
	if p.MaskingConfig == nil {
		p.MaskingConfig = map[string]interface{}{}
	}

	principals, err := s.getPrincipals(ctx, p.ID)
	if err != nil {
		return nil, err
	}
	p.Principals = principals

	return &p, nil
}

// CreatePolicy inserts a new policy and its principals in a transaction.
func (s *PolicyStore) CreatePolicy(ctx context.Context, create models.PolicyCreate, createdBy string) (*models.Policy, error) {
	txCtx, cancel := context.WithTimeout(ctx, txTimeout)
	defer cancel()

	tx, err := s.pool.Begin(txCtx)
	if err != nil {
		return nil, fmt.Errorf("beginning transaction: %w", err)
	}
	defer tx.Rollback(txCtx)

	// Marshal masking config to JSON.
	maskingCols := create.MaskingColumns
	if maskingCols == nil {
		maskingCols = []string{}
	}
	var maskingConfigJSON []byte
	if create.MaskingConfig != nil {
		var merr error
		maskingConfigJSON, merr = json.Marshal(create.MaskingConfig)
		if merr != nil {
			maskingConfigJSON = []byte("{}")
		}
	} else {
		maskingConfigJSON = []byte("{}")
	}

	// Normalize filter expression for row_filter policies.
	var filterExpr *string
	if create.FilterExpression != "" {
		filterExpr = &create.FilterExpression
	}

	var p models.Policy
	var returnedMaskingConfig []byte
	err = tx.QueryRow(txCtx, `
		INSERT INTO data_policies
			(name, description, policy_type, catalog_pattern,
			 namespace_pattern, table_pattern, effect, priority,
			 is_enabled, created_by, updated_by,
			 masking_columns, masking_function, masking_config,
			 filter_expression)
		VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $10, $11, $12, $13, $14)
		RETURNING id, name, COALESCE(description, ''), policy_type, catalog_pattern,
		          namespace_pattern, table_pattern, effect, priority,
		          is_enabled, created_by, updated_by, created_at, updated_at,
		          masking_columns, COALESCE(masking_function, ''), masking_config,
		          COALESCE(filter_expression, '')
	`,
		create.Name, create.Description, create.PolicyType,
		create.CatalogPattern, create.NamespacePattern, create.TablePattern,
		create.Effect, create.Priority, create.IsEnabled, createdBy,
		maskingCols, create.MaskingFunction, maskingConfigJSON,
		filterExpr,
	).Scan(
		&p.ID, &p.Name, &p.Description, &p.PolicyType,
		&p.CatalogPattern, &p.NamespacePattern, &p.TablePattern,
		&p.Effect, &p.Priority, &p.IsEnabled,
		&p.CreatedBy, &p.UpdatedBy, &p.CreatedAt, &p.UpdatedAt,
		&p.MaskingColumns, &p.MaskingFunction, &returnedMaskingConfig,
		&p.FilterExpression,
	)
	if err != nil {
		return nil, fmt.Errorf("inserting policy: %w", err)
	}
	if returnedMaskingConfig != nil {
		if uerr := json.Unmarshal(returnedMaskingConfig, &p.MaskingConfig); uerr != nil {
			p.MaskingConfig = map[string]interface{}{}
		}
	}
	if p.MaskingColumns == nil {
		p.MaskingColumns = []string{}
	}
	if p.MaskingConfig == nil {
		p.MaskingConfig = map[string]interface{}{}
	}

	principals, err := insertPrincipals(txCtx, tx, p.ID, create.GroupIDs, create.UserIDs)
	if err != nil {
		return nil, err
	}
	p.Principals = principals

	if err := tx.Commit(txCtx); err != nil {
		return nil, fmt.Errorf("committing transaction: %w", err)
	}

	return &p, nil
}

// UpdatePolicy partially updates a policy and replaces its principals.
func (s *PolicyStore) UpdatePolicy(ctx context.Context, id string, update models.PolicyUpdate, updatedBy string) (*models.Policy, error) {
	txCtx, cancel := context.WithTimeout(ctx, txTimeout)
	defer cancel()

	tx, err := s.pool.Begin(txCtx)
	if err != nil {
		return nil, fmt.Errorf("beginning transaction: %w", err)
	}
	defer tx.Rollback(txCtx)

	// Build dynamic SET clauses.
	setClauses := "updated_by = $2, updated_at = NOW()"
	args := []interface{}{id, updatedBy}
	argIdx := 3

	if update.Name != nil {
		setClauses += fmt.Sprintf(", name = $%d", argIdx)
		args = append(args, *update.Name)
		argIdx++
	}
	if update.Description != nil {
		setClauses += fmt.Sprintf(", description = $%d", argIdx)
		args = append(args, *update.Description)
		argIdx++
	}
	if update.CatalogPattern != nil {
		setClauses += fmt.Sprintf(", catalog_pattern = $%d", argIdx)
		args = append(args, *update.CatalogPattern)
		argIdx++
	}
	if update.NamespacePattern != nil {
		setClauses += fmt.Sprintf(", namespace_pattern = $%d", argIdx)
		args = append(args, *update.NamespacePattern)
		argIdx++
	}
	if update.TablePattern != nil {
		setClauses += fmt.Sprintf(", table_pattern = $%d", argIdx)
		args = append(args, *update.TablePattern)
		argIdx++
	}
	if update.Effect != nil {
		setClauses += fmt.Sprintf(", effect = $%d", argIdx)
		args = append(args, *update.Effect)
		argIdx++
	}
	if update.Priority != nil {
		setClauses += fmt.Sprintf(", priority = $%d", argIdx)
		args = append(args, *update.Priority)
		argIdx++
	}
	if update.IsEnabled != nil {
		setClauses += fmt.Sprintf(", is_enabled = $%d", argIdx)
		args = append(args, *update.IsEnabled)
		argIdx++
	}
	if update.MaskingColumns != nil {
		setClauses += fmt.Sprintf(", masking_columns = $%d", argIdx)
		args = append(args, update.MaskingColumns)
		argIdx++
	}
	if update.MaskingFunction != nil {
		setClauses += fmt.Sprintf(", masking_function = $%d", argIdx)
		args = append(args, *update.MaskingFunction)
		argIdx++
	}
	if update.MaskingConfig != nil {
		mcJSON, merr := json.Marshal(update.MaskingConfig)
		if merr != nil {
			mcJSON = []byte("{}")
		}
		setClauses += fmt.Sprintf(", masking_config = $%d", argIdx)
		args = append(args, mcJSON)
		argIdx++
	}
	if update.FilterExpression != nil {
		setClauses += fmt.Sprintf(", filter_expression = $%d", argIdx)
		args = append(args, *update.FilterExpression)
		argIdx++
	}

	// SECURITY: setClauses contains only hardcoded column names with parameterized
	// values ($N placeholders). Never interpolate user input into setClauses.
	query := fmt.Sprintf(`
		UPDATE data_policies SET %s
		WHERE id = $1
		RETURNING id, name, COALESCE(description, ''), policy_type, catalog_pattern,
		          namespace_pattern, table_pattern, effect, priority,
		          is_enabled, created_by, updated_by, created_at, updated_at,
		          masking_columns, COALESCE(masking_function, ''), masking_config,
		          COALESCE(filter_expression, '')
	`, setClauses)

	var p models.Policy
	var maskingConfigJSON []byte
	err = tx.QueryRow(txCtx, query, args...).Scan(
		&p.ID, &p.Name, &p.Description, &p.PolicyType,
		&p.CatalogPattern, &p.NamespacePattern, &p.TablePattern,
		&p.Effect, &p.Priority, &p.IsEnabled,
		&p.CreatedBy, &p.UpdatedBy, &p.CreatedAt, &p.UpdatedAt,
		&p.MaskingColumns, &p.MaskingFunction, &maskingConfigJSON,
		&p.FilterExpression,
	)
	if err != nil {
		if err == pgx.ErrNoRows {
			return nil, nil
		}
		return nil, fmt.Errorf("updating policy %s: %w", id, err)
	}
	if maskingConfigJSON != nil {
		if uerr := json.Unmarshal(maskingConfigJSON, &p.MaskingConfig); uerr != nil {
			p.MaskingConfig = map[string]interface{}{}
		}
	}
	if p.MaskingColumns == nil {
		p.MaskingColumns = []string{}
	}
	if p.MaskingConfig == nil {
		p.MaskingConfig = map[string]interface{}{}
	}

	// Replace principals if either list is provided.
	if update.GroupIDs != nil || update.UserIDs != nil {
		_, err = tx.Exec(txCtx, `DELETE FROM policy_principals WHERE policy_id = $1`, id)
		if err != nil {
			return nil, fmt.Errorf("deleting old principals: %w", err)
		}

		groupIDs := update.GroupIDs
		if groupIDs == nil {
			groupIDs = []string{}
		}
		userIDs := update.UserIDs
		if userIDs == nil {
			userIDs = []string{}
		}

		principals, err := insertPrincipals(txCtx, tx, p.ID, groupIDs, userIDs)
		if err != nil {
			return nil, err
		}
		p.Principals = principals
	} else {
		principals, err := getPrincipalsTx(txCtx, tx, p.ID)
		if err != nil {
			return nil, err
		}
		p.Principals = principals
	}

	if err := tx.Commit(txCtx); err != nil {
		return nil, fmt.Errorf("committing transaction: %w", err)
	}

	return &p, nil
}

// DeletePolicy removes a policy and its principals (via CASCADE or explicit delete).
func (s *PolicyStore) DeletePolicy(ctx context.Context, id string) error {
	tag, err := s.pool.Exec(ctx, `DELETE FROM data_policies WHERE id = $1`, id)
	if err != nil {
		return fmt.Errorf("deleting policy %s: %w", id, err)
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("policy not found: %s", id)
	}
	return nil
}

// GetEnabledPolicies returns only enabled policies with principals (used for evaluation).
func (s *PolicyStore) GetEnabledPolicies(ctx context.Context) ([]models.Policy, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT id, name, COALESCE(description, ''), policy_type, catalog_pattern,
		       namespace_pattern, table_pattern, effect, priority,
		       is_enabled, created_by, updated_by, created_at, updated_at,
		       masking_columns, COALESCE(masking_function, ''), masking_config,
		       COALESCE(filter_expression, '')
		FROM data_policies
		WHERE is_enabled = true
		ORDER BY priority DESC
	`)
	if err != nil {
		return nil, fmt.Errorf("querying enabled policies: %w", err)
	}
	defer rows.Close()

	policies, err := scanPolicies(rows)
	if err != nil {
		return nil, err
	}

	return s.attachPrincipals(ctx, policies)
}

// scanPolicies reads policy rows into a slice.
func scanPolicies(rows pgx.Rows) ([]models.Policy, error) {
	policies := []models.Policy{}
	for rows.Next() {
		var p models.Policy
		var maskingConfigJSON []byte
		err := rows.Scan(
			&p.ID, &p.Name, &p.Description, &p.PolicyType,
			&p.CatalogPattern, &p.NamespacePattern, &p.TablePattern,
			&p.Effect, &p.Priority, &p.IsEnabled,
			&p.CreatedBy, &p.UpdatedBy, &p.CreatedAt, &p.UpdatedAt,
			&p.MaskingColumns, &p.MaskingFunction, &maskingConfigJSON,
			&p.FilterExpression,
		)
		if err != nil {
			return nil, fmt.Errorf("scanning policy row: %w", err)
		}
		if maskingConfigJSON != nil {
			if uerr := json.Unmarshal(maskingConfigJSON, &p.MaskingConfig); uerr != nil {
				p.MaskingConfig = map[string]interface{}{}
			}
		}
		if p.MaskingColumns == nil {
			p.MaskingColumns = []string{}
		}
		if p.MaskingConfig == nil {
			p.MaskingConfig = map[string]interface{}{}
		}
		policies = append(policies, p)
	}
	return policies, rows.Err()
}

// attachPrincipals loads principals for each policy in the slice.
func (s *PolicyStore) attachPrincipals(ctx context.Context, policies []models.Policy) ([]models.Policy, error) {
	if len(policies) == 0 {
		return policies, nil
	}

	ids := make([]string, len(policies))
	for i, p := range policies {
		ids[i] = p.ID
	}

	rows, err := s.pool.Query(ctx, `
		SELECT id, policy_id, group_id, user_id
		FROM policy_principals
		WHERE policy_id = ANY($1)
	`, ids)
	if err != nil {
		return nil, fmt.Errorf("querying principals: %w", err)
	}
	defer rows.Close()

	principalMap := make(map[string][]models.Principal)
	for rows.Next() {
		var pr models.Principal
		if err := rows.Scan(&pr.ID, &pr.PolicyID, &pr.GroupID, &pr.UserID); err != nil {
			return nil, fmt.Errorf("scanning principal row: %w", err)
		}
		principalMap[pr.PolicyID] = append(principalMap[pr.PolicyID], pr)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}

	result := make([]models.Policy, len(policies))
	for i, p := range policies {
		p.Principals = principalMap[p.ID]
		if p.Principals == nil {
			p.Principals = []models.Principal{}
		}
		result[i] = p
	}

	return result, nil
}

// getPrincipals loads principals for a single policy.
func (s *PolicyStore) getPrincipals(ctx context.Context, policyID string) ([]models.Principal, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT id, policy_id, group_id, user_id
		FROM policy_principals
		WHERE policy_id = $1
	`, policyID)
	if err != nil {
		return nil, fmt.Errorf("querying principals for %s: %w", policyID, err)
	}
	defer rows.Close()

	return scanPrincipals(rows)
}

// getPrincipalsTx loads principals within a transaction.
func getPrincipalsTx(ctx context.Context, tx pgx.Tx, policyID string) ([]models.Principal, error) {
	rows, err := tx.Query(ctx, `
		SELECT id, policy_id, group_id, user_id
		FROM policy_principals
		WHERE policy_id = $1
	`, policyID)
	if err != nil {
		return nil, fmt.Errorf("querying principals for %s: %w", policyID, err)
	}
	defer rows.Close()

	return scanPrincipals(rows)
}

func scanPrincipals(rows pgx.Rows) ([]models.Principal, error) {
	var principals []models.Principal
	for rows.Next() {
		var pr models.Principal
		if err := rows.Scan(&pr.ID, &pr.PolicyID, &pr.GroupID, &pr.UserID); err != nil {
			return nil, fmt.Errorf("scanning principal: %w", err)
		}
		principals = append(principals, pr)
	}
	if principals == nil {
		principals = []models.Principal{}
	}
	return principals, rows.Err()
}

// insertPrincipals inserts group and user principals for a policy within a transaction.
func insertPrincipals(ctx context.Context, tx pgx.Tx, policyID string, groupIDs, userIDs []string) ([]models.Principal, error) {
	var principals []models.Principal

	for _, gid := range groupIDs {
		var pr models.Principal
		err := tx.QueryRow(ctx, `
			INSERT INTO policy_principals (policy_id, group_id)
			VALUES ($1, $2)
			RETURNING id, policy_id, group_id, user_id
		`, policyID, gid).Scan(&pr.ID, &pr.PolicyID, &pr.GroupID, &pr.UserID)
		if err != nil {
			return nil, fmt.Errorf("inserting group principal: %w", err)
		}
		principals = append(principals, pr)
	}

	for _, uid := range userIDs {
		var pr models.Principal
		err := tx.QueryRow(ctx, `
			INSERT INTO policy_principals (policy_id, user_id)
			VALUES ($1, $2)
			RETURNING id, policy_id, group_id, user_id
		`, policyID, uid).Scan(&pr.ID, &pr.PolicyID, &pr.GroupID, &pr.UserID)
		if err != nil {
			return nil, fmt.Errorf("inserting user principal: %w", err)
		}
		principals = append(principals, pr)
	}

	if principals == nil {
		principals = []models.Principal{}
	}
	return principals, nil
}
