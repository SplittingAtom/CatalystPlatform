import { linter, Diagnostic, lintGutter, lintKeymap } from "@codemirror/lint";
import { EditorView } from "@codemirror/view";
import { Parser } from "node-sql-parser";

// Singleton parser instance for performance
const parser = new Parser();

/**
 * Parse SQL and return diagnostics for any syntax errors.
 * Uses PostgreSQL grammar which is compatible with DuckDB/DataFusion.
 */
function parseSql(sql: string, view: EditorView): Diagnostic[] {
  const trimmed = sql.trim();
  if (!trimmed) return [];

  try {
    // Use PostgreSQL dialect for DuckDB/DataFusion compatibility
    parser.astify(trimmed, { database: "PostgreSQL" });
    return [];
  } catch (error) {
    // Extract error information from parser exception
    const err = error as Error & {
      location?: {
        start: { line: number; column: number; offset: number };
        end?: { line: number; column: number; offset: number };
      };
      expected?: Array<{ type: string; text: string; description?: string }>;
      found?: string;
    };

    const doc = view.state.doc;
    let from = 0;
    let to = trimmed.length;
    let message = err.message || "SQL syntax error";

    // Try to extract position from error location
    if (err.location?.start) {
      const startLine = err.location.start.line;
      const startCol = err.location.start.column;

      // Convert line/column to absolute offset
      if (startLine >= 1 && startLine <= doc.lines) {
        const line = doc.line(startLine);
        from = line.from + Math.max(0, startCol - 1);

        // If we have an end location, use it; otherwise highlight until end of line
        if (err.location.end) {
          const endLine = err.location.end.line;
          const endCol = err.location.end.column;
          if (endLine >= 1 && endLine <= doc.lines) {
            const endLineObj = doc.line(endLine);
            to = endLineObj.from + Math.min(endCol, endLineObj.length);
          }
        } else {
          // Find the token at the error position - look for word boundary
          const textAfter = doc.sliceString(from, line.to);
          const match = textAfter.match(/^\w+/);
          if (match) {
            to = from + match[0].length;
          } else {
            // Just highlight one character
            to = Math.min(from + 1, doc.length);
          }
        }
      }
    }

    // Ensure valid range
    from = Math.max(0, Math.min(from, doc.length));
    to = Math.max(from, Math.min(to, doc.length));
    if (from === to && from < doc.length) {
      to = from + 1;
    }

    // Simplify the error message for common cases
    if (message.includes("Syntax error")) {
      // Extract useful part from verbose parser messages
      const syntaxMatch = message.match(/Syntax error[^.]*\./);
      if (syntaxMatch) {
        message = syntaxMatch[0];
      }
    }

    // Add hint about expected tokens if available
    if (err.expected && err.expected.length > 0 && err.expected.length <= 5) {
      const expectedTokens = err.expected
        .map((e) => e.description || e.text || e.type)
        .filter(Boolean)
        .slice(0, 3);
      if (expectedTokens.length > 0) {
        message += ` Expected: ${expectedTokens.join(", ")}`;
      }
    }

    return [
      {
        from,
        to,
        severity: "error",
        message,
        source: "sql",
      },
    ];
  }
}

/**
 * Create a CodeMirror linter extension for SQL syntax validation.
 * @param delay - Debounce delay in milliseconds (default 300ms)
 */
export function createSqlLinter(delay = 300) {
  return linter((view) => parseSql(view.state.doc.toString(), view), { delay });
}

export { lintGutter, lintKeymap };
