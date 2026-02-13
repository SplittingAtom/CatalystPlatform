/**
 * Split SQL text into individual statements, respecting string literals and comments.
 *
 * Handles:
 * - Single-quoted strings: 'hello'
 * - Escaped single quotes (SQL standard): 'don''t'
 * - Backslash-escaped quotes (PostgreSQL): 'it\'s here'
 * - Double-quoted identifiers: "my column"
 * - Line comments: -- comment
 * - Block comments: /* comment *​/
 *
 * Note: Unterminated strings will consume the rest of the document,
 * including any semicolons, treating it as one statement.
 */

export interface SqlStatementRange {
  /** The trimmed statement text (without trailing semicolon) */
  text: string;
  /** Character offset of the statement start in the original string */
  from: number;
  /** Character offset of the statement end (at or after the semicolon) */
  to: number;
}

/**
 * Split SQL into statements by semicolons, respecting quotes and comments.
 * Returns ranges with offsets into the original string.
 */
export function splitSqlStatements(sql: string): SqlStatementRange[] {
  const statements: SqlStatementRange[] = [];
  let stmtStart = 0;
  let inSingleQuote = false;
  let inDoubleQuote = false;
  let inLineComment = false;
  let inBlockComment = false;

  for (let i = 0; i < sql.length; i++) {
    const ch = sql[i];
    const next = sql[i + 1];

    // Line comment start
    if (!inSingleQuote && !inDoubleQuote && !inBlockComment && !inLineComment) {
      if (ch === "-" && next === "-") {
        inLineComment = true;
        i++; // skip second dash
        continue;
      }
      if (ch === "/" && next === "*") {
        inBlockComment = true;
        i++; // skip asterisk
        continue;
      }
    }

    // Line comment end
    if (inLineComment) {
      if (ch === "\n") {
        inLineComment = false;
      }
      continue;
    }

    // Block comment end
    if (inBlockComment) {
      if (ch === "*" && next === "/") {
        inBlockComment = false;
        i++; // skip slash
      }
      continue;
    }

    // Backslash escapes inside strings (PostgreSQL supports \' and \")
    if ((inSingleQuote || inDoubleQuote) && ch === "\\") {
      i++; // skip the escaped character
      continue;
    }

    // String literals
    if (!inDoubleQuote && ch === "'") {
      if (inSingleQuote) {
        // Check for SQL-standard escaped quote ''
        if (next === "'") {
          i++; // skip escaped quote
          continue;
        }
        inSingleQuote = false;
      } else {
        inSingleQuote = true;
      }
      continue;
    }

    if (!inSingleQuote && ch === '"') {
      if (inDoubleQuote) {
        // Check for escaped quote ""
        if (next === '"') {
          i++; // skip escaped quote
          continue;
        }
        inDoubleQuote = false;
      } else {
        inDoubleQuote = true;
      }
      continue;
    }

    // Statement terminator (only outside quotes and comments)
    if (ch === ";" && !inSingleQuote && !inDoubleQuote) {
      const raw = sql.slice(stmtStart, i);
      const trimmed = raw.trim();
      if (trimmed) {
        statements.push({ text: trimmed, from: stmtStart, to: i + 1 });
      }
      stmtStart = i + 1;
    }
  }

  // Final statement (no trailing semicolon)
  const raw = sql.slice(stmtStart);
  const trimmed = raw.trim();
  if (trimmed) {
    statements.push({ text: trimmed, from: stmtStart, to: sql.length });
  }

  return statements;
}

/**
 * Find the statement range that contains the given cursor position.
 * If the cursor is between statements (on whitespace), returns the next statement.
 * If no statements exist, returns null.
 */
export function findStatementAtCursor(sql: string, cursor: number): SqlStatementRange | null {
  const statements = splitSqlStatements(sql);
  if (statements.length === 0) return null;

  // Find the statement whose raw range (from..to) contains the cursor
  for (const stmt of statements) {
    if (cursor >= stmt.from && cursor < stmt.to) {
      return stmt;
    }
  }

  // Cursor is after the last statement (e.g., trailing whitespace)
  // Return the last statement
  return statements[statements.length - 1];
}
