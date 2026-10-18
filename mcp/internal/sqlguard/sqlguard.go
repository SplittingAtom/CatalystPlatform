// Package sqlguard is the local read-only SQL check in front of
// query_sql_readonly and query_event_log (CAT-214, ported in CAT-221).
//
// It is a tokenizer, not a parser, and is deliberately stricter than
// core/sql_guard.py's DuckDB parser: anything it cannot prove is one
// read-only statement is refused. The API re-checks with DuckDB because the
// tools send read_only=true, so a statement must pass both. The two
// classifiers share tests/sql_guard_corpus.yaml.
package sqlguard

import (
	"errors"
	"fmt"
)

// ErrNotReadOnly is wrapped by every refusal.
var ErrNotReadOnly = errors.New("not a single read-only SELECT")

// startKeywords may begin a read-only statement (DuckDB parses these as SELECT).
var startKeywords = map[string]bool{
	"SELECT": true, "WITH": true, "FROM": true, "VALUES": true,
	"DESCRIBE": true, "SHOW": true, "SUMMARIZE": true, "TABLE": true,
}

// forbiddenKeywords may not appear anywhere outside literals and quoted
// identifiers: they cover the main statement after a WITH list, dynamic
// PIVOT (which expands to CREATE TYPE) and every statement class DuckDB
// treats as non-SELECT. An unquoted column with one of these names is
// refused too; quoting it ("set") passes.
var forbiddenKeywords = map[string]bool{
	"INSERT": true, "UPDATE": true, "DELETE": true, "MERGE": true, "UPSERT": true,
	"CREATE": true, "DROP": true, "ALTER": true, "TRUNCATE": true,
	"COPY": true, "EXPORT": true, "IMPORT": true, "ATTACH": true, "DETACH": true,
	"INSTALL": true, "LOAD": true, "SET": true, "RESET": true, "PRAGMA": true,
	"CALL": true, "VACUUM": true, "CHECKPOINT": true, "USE": true,
	"BEGIN": true, "COMMIT": true, "ROLLBACK": true, "ABORT": true,
	"PREPARE": true, "EXECUTE": true, "DEALLOCATE": true,
	"GRANT": true, "REVOKE": true, "PIVOT": true, "PIVOT_WIDER": true,
}

// Violation is a refusal. Its message matches the Python classifier's
// wording, because it reaches the model as the tool result's detail.
type Violation struct{ message string }

func (v *Violation) Error() string { return v.message }

// Is makes every Violation match ErrNotReadOnly.
func (v *Violation) Is(target error) bool { return target == ErrNotReadOnly }

func violation(format string, args ...any) error {
	return &Violation{message: fmt.Sprintf(format, args...)}
}

// RequireSingleSelect returns nil only for exactly one statement that starts
// with a read-only keyword and contains no forbidden keyword.
func RequireSingleSelect(sql string) error {
	tokens, err := scan(sql)
	if err != nil {
		return violation("SQL could not be classified; only SELECT queries are allowed")
	}
	statements := splitStatements(tokens)
	if len(statements) != 1 {
		return violation("Expected exactly one SELECT statement, got %d", len(statements))
	}
	stmt := statements[0]
	first := stmt[0]
	if !(first.kind == kindPunct && first.text == "(") && !(first.kind == kindWord && startKeywords[first.text]) {
		return violation("Only SELECT queries are allowed (got %s)", label(first))
	}
	for _, tok := range stmt {
		if tok.kind == kindWord && forbiddenKeywords[tok.text] {
			return violation("Only SELECT queries are allowed (got %s)", tok.text)
		}
	}
	return nil
}

// CheckPredicate refuses a WHERE predicate that carries a comment, a ';' or
// anything unscannable, so it cannot cut off the clauses composed after it
// (query_event_log's dedup and LIMIT; owner decision 2026-10-18).
func CheckPredicate(predicate string) error {
	tokens, err := scan(predicate)
	if err != nil {
		return violation("where could not be classified")
	}
	for _, tok := range tokens {
		if tok.kind == kindComment || tok.kind == kindSemicolon {
			return violation("where must not contain SQL comments or ';'")
		}
	}
	return nil
}

// splitStatements drops comments and splits on ';', keeping non-empty statements.
func splitStatements(tokens []token) [][]token {
	var out [][]token
	var current []token
	for _, tok := range tokens {
		switch tok.kind {
		case kindComment:
		case kindSemicolon:
			if len(current) > 0 {
				out = append(out, current)
			}
			current = nil
		default:
			current = append(current, tok)
		}
	}
	if len(current) > 0 {
		out = append(out, current)
	}
	return out
}

func label(tok token) string {
	if tok.kind == kindWord {
		return tok.text
	}
	return fmt.Sprintf("%q", tok.text)
}
