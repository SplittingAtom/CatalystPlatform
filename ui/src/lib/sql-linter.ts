import { linter, Diagnostic, lintGutter, lintKeymap } from "@codemirror/lint";
import { EditorView } from "@codemirror/view";
import { Parser } from "node-sql-parser";
import { splitSqlStatements } from "./sql-split";

// Singleton parser instance for performance
const parser = new Parser();

/**
 * Parse a single SQL statement and return diagnostics for any syntax errors.
 * @param stmt - The trimmed SQL statement text
 * @param offsetInDoc - The character offset of the raw statement start within the full document
 * @param rawText - The raw (untrimmed) text slice from the document for this statement
 * @param view - The CodeMirror EditorView
 */
function parseStatement(stmt: string, offsetInDoc: number, rawText: string, view: EditorView): Diagnostic[] {
  if (!stmt) return [];

  // Leading whitespace in the raw text so we can offset error positions correctly
  const leadingWs = rawText.length - rawText.trimStart().length;

  try {
    parser.astify(stmt, { database: "PostgreSQL" });
    return [];
  } catch (error) {
    const err = error as Error & {
      location?: {
        start: { line: number; column: number; offset: number };
        end?: { line: number; column: number; offset: number };
      };
      expected?: Array<{ type: string; text: string; description?: string }>;
      found?: string;
    };

    const doc = view.state.doc;
    // The trimmed statement starts at this offset in the document
    const trimmedOffset = offsetInDoc + leadingWs;
    let from = trimmedOffset;
    let to = trimmedOffset + stmt.length;
    let message = err.message || "SQL syntax error";

    if (err.location?.start) {
      // The parser reports line/column relative to the trimmed statement text.
      const stmtLines = stmt.split("\n");
      const errLine = err.location.start.line; // 1-based
      const errCol = err.location.start.column; // 1-based

      if (errLine >= 1 && errLine <= stmtLines.length) {
        let stmtOffset = 0;
        for (let i = 0; i < errLine - 1; i++) {
          stmtOffset += stmtLines[i].length + 1; // +1 for newline
        }
        stmtOffset += Math.max(0, errCol - 1);

        from = trimmedOffset + stmtOffset;

        if (err.location.end) {
          let endOffset = 0;
          for (let i = 0; i < err.location.end.line - 1; i++) {
            endOffset += stmtLines[i].length + 1;
          }
          endOffset += Math.min(err.location.end.column, (stmtLines[err.location.end.line - 1] || "").length);
          to = trimmedOffset + endOffset;
        } else {
          const textAfter = doc.sliceString(from, Math.min(from + 50, doc.length));
          const match = textAfter.match(/^\w+/);
          to = match ? from + match[0].length : Math.min(from + 1, doc.length);
        }
      } else {
        from = trimmedOffset;
        to = Math.min(from + 1, doc.length);
      }
    }

    // Ensure valid range
    from = Math.max(0, Math.min(from, doc.length));
    to = Math.max(from, Math.min(to, doc.length));
    if (from === to && from < doc.length) {
      to = from + 1;
    }

    if (message.includes("Syntax error")) {
      const syntaxMatch = message.match(/Syntax error[^.]*\./);
      if (syntaxMatch) {
        message = syntaxMatch[0];
      }
    }

    if (err.expected && err.expected.length > 0 && err.expected.length <= 5) {
      const expectedTokens = err.expected
        .map((e) => e.description || e.text || e.type)
        .filter(Boolean)
        .slice(0, 3);
      if (expectedTokens.length > 0) {
        message += ` Expected: ${expectedTokens.join(", ")}`;
      }
    }

    return [{ from, to, severity: "error", message, source: "sql" }];
  }
}

/**
 * Parse SQL and return diagnostics for any syntax errors.
 * Supports multiple statements separated by semicolons.
 * Uses splitSqlStatements() which respects string literals and comments.
 */
function parseSql(sql: string, view: EditorView): Diagnostic[] {
  if (!sql.trim()) return [];

  const diagnostics: Diagnostic[] = [];
  const statements = splitSqlStatements(sql);

  for (const stmt of statements) {
    // Get raw text from the document for offset calculation
    const rawText = sql.slice(stmt.from, stmt.to).replace(/;$/, "");
    diagnostics.push(...parseStatement(stmt.text, stmt.from, rawText, view));
  }

  return diagnostics;
}

/**
 * Create a CodeMirror linter extension for SQL syntax validation.
 * @param delay - Debounce delay in milliseconds (default 300ms)
 */
export function createSqlLinter(delay = 300) {
  return linter((view) => parseSql(view.state.doc.toString(), view), { delay });
}

export { lintGutter, lintKeymap };
