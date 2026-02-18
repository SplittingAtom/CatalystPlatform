/**
 * DuckDB SQL function definitions for autocomplete.
 * Each entry provides name, signature, return type, description, and category.
 */

export interface SqlFunctionDef {
  readonly name: string;
  readonly signature: string;
  readonly returnType: string;
  readonly description: string;
  readonly category: SqlFunctionCategory;
}

export type SqlFunctionCategory = "aggregate" | "string" | "numeric" | "date_time" | "conversion" | "conditional" | "list" | "window";

export const SQL_FUNCTIONS: readonly SqlFunctionDef[] = [
  // ── Aggregate ──
  { name: "COUNT", signature: "COUNT(expr)", returnType: "BIGINT", description: "Count non-null values", category: "aggregate" },
  { name: "COUNT_STAR", signature: "COUNT(*)", returnType: "BIGINT", description: "Count all rows", category: "aggregate" },
  { name: "SUM", signature: "SUM(expr)", returnType: "numeric", description: "Sum of values", category: "aggregate" },
  { name: "AVG", signature: "AVG(expr)", returnType: "DOUBLE", description: "Average of values", category: "aggregate" },
  { name: "MIN", signature: "MIN(expr)", returnType: "same", description: "Minimum value", category: "aggregate" },
  { name: "MAX", signature: "MAX(expr)", returnType: "same", description: "Maximum value", category: "aggregate" },
  { name: "STDDEV", signature: "STDDEV(expr)", returnType: "DOUBLE", description: "Standard deviation (sample)", category: "aggregate" },
  { name: "STDDEV_POP", signature: "STDDEV_POP(expr)", returnType: "DOUBLE", description: "Standard deviation (population)", category: "aggregate" },
  { name: "VARIANCE", signature: "VARIANCE(expr)", returnType: "DOUBLE", description: "Variance (sample)", category: "aggregate" },
  { name: "MEDIAN", signature: "MEDIAN(expr)", returnType: "same", description: "Median value", category: "aggregate" },
  { name: "MODE", signature: "MODE(expr)", returnType: "same", description: "Most frequent value", category: "aggregate" },
  { name: "STRING_AGG", signature: "STRING_AGG(expr, sep)", returnType: "VARCHAR", description: "Concatenate strings with separator", category: "aggregate" },
  { name: "ARRAY_AGG", signature: "ARRAY_AGG(expr)", returnType: "LIST", description: "Collect values into array", category: "aggregate" },
  { name: "APPROX_COUNT_DISTINCT", signature: "APPROX_COUNT_DISTINCT(expr)", returnType: "BIGINT", description: "Approximate distinct count", category: "aggregate" },
  { name: "QUANTILE_CONT", signature: "QUANTILE_CONT(expr, q)", returnType: "DOUBLE", description: "Continuous quantile", category: "aggregate" },

  // ── String ──
  { name: "LENGTH", signature: "LENGTH(str)", returnType: "INTEGER", description: "String length", category: "string" },
  { name: "LOWER", signature: "LOWER(str)", returnType: "VARCHAR", description: "Convert to lowercase", category: "string" },
  { name: "UPPER", signature: "UPPER(str)", returnType: "VARCHAR", description: "Convert to uppercase", category: "string" },
  { name: "TRIM", signature: "TRIM(str)", returnType: "VARCHAR", description: "Remove leading/trailing whitespace", category: "string" },
  { name: "LTRIM", signature: "LTRIM(str)", returnType: "VARCHAR", description: "Remove leading whitespace", category: "string" },
  { name: "RTRIM", signature: "RTRIM(str)", returnType: "VARCHAR", description: "Remove trailing whitespace", category: "string" },
  { name: "SUBSTRING", signature: "SUBSTRING(str, start, len)", returnType: "VARCHAR", description: "Extract substring", category: "string" },
  { name: "REPLACE", signature: "REPLACE(str, from, to)", returnType: "VARCHAR", description: "Replace occurrences in string", category: "string" },
  { name: "CONCAT", signature: "CONCAT(str1, str2, ...)", returnType: "VARCHAR", description: "Concatenate strings", category: "string" },
  { name: "CONCAT_WS", signature: "CONCAT_WS(sep, str1, str2, ...)", returnType: "VARCHAR", description: "Concatenate with separator", category: "string" },
  { name: "SPLIT_PART", signature: "SPLIT_PART(str, sep, index)", returnType: "VARCHAR", description: "Split and return part", category: "string" },
  { name: "STARTS_WITH", signature: "STARTS_WITH(str, prefix)", returnType: "BOOLEAN", description: "Check if string starts with prefix", category: "string" },
  { name: "ENDS_WITH", signature: "ENDS_WITH(str, suffix)", returnType: "BOOLEAN", description: "Check if string ends with suffix", category: "string" },
  { name: "CONTAINS", signature: "CONTAINS(str, search)", returnType: "BOOLEAN", description: "Check if string contains substring", category: "string" },
  { name: "REGEXP_MATCHES", signature: "REGEXP_MATCHES(str, pattern)", returnType: "BOOLEAN", description: "Regex match check", category: "string" },
  { name: "REGEXP_REPLACE", signature: "REGEXP_REPLACE(str, pattern, repl)", returnType: "VARCHAR", description: "Regex replace", category: "string" },
  { name: "REGEXP_EXTRACT", signature: "REGEXP_EXTRACT(str, pattern, group)", returnType: "VARCHAR", description: "Extract regex group", category: "string" },
  { name: "LEFT", signature: "LEFT(str, n)", returnType: "VARCHAR", description: "First n characters", category: "string" },
  { name: "RIGHT", signature: "RIGHT(str, n)", returnType: "VARCHAR", description: "Last n characters", category: "string" },
  { name: "LPAD", signature: "LPAD(str, len, pad)", returnType: "VARCHAR", description: "Pad string from left", category: "string" },
  { name: "RPAD", signature: "RPAD(str, len, pad)", returnType: "VARCHAR", description: "Pad string from right", category: "string" },
  { name: "REVERSE", signature: "REVERSE(str)", returnType: "VARCHAR", description: "Reverse string", category: "string" },

  // ── Numeric ──
  { name: "ABS", signature: "ABS(x)", returnType: "numeric", description: "Absolute value", category: "numeric" },
  { name: "CEIL", signature: "CEIL(x)", returnType: "BIGINT", description: "Round up to nearest integer", category: "numeric" },
  { name: "FLOOR", signature: "FLOOR(x)", returnType: "BIGINT", description: "Round down to nearest integer", category: "numeric" },
  { name: "ROUND", signature: "ROUND(x, decimals)", returnType: "numeric", description: "Round to decimal places", category: "numeric" },
  { name: "POWER", signature: "POWER(base, exp)", returnType: "DOUBLE", description: "Raise to power", category: "numeric" },
  { name: "SQRT", signature: "SQRT(x)", returnType: "DOUBLE", description: "Square root", category: "numeric" },
  { name: "LOG", signature: "LOG(x)", returnType: "DOUBLE", description: "Natural logarithm", category: "numeric" },
  { name: "LOG2", signature: "LOG2(x)", returnType: "DOUBLE", description: "Base-2 logarithm", category: "numeric" },
  { name: "LOG10", signature: "LOG10(x)", returnType: "DOUBLE", description: "Base-10 logarithm", category: "numeric" },
  { name: "MOD", signature: "MOD(x, y)", returnType: "numeric", description: "Modulo (remainder)", category: "numeric" },
  { name: "GREATEST", signature: "GREATEST(a, b, ...)", returnType: "same", description: "Largest of arguments", category: "numeric" },
  { name: "LEAST", signature: "LEAST(a, b, ...)", returnType: "same", description: "Smallest of arguments", category: "numeric" },
  { name: "RANDOM", signature: "RANDOM()", returnType: "DOUBLE", description: "Random number 0-1", category: "numeric" },

  // ── Date/Time ──
  { name: "CURRENT_DATE", signature: "CURRENT_DATE", returnType: "DATE", description: "Current date", category: "date_time" },
  { name: "CURRENT_TIMESTAMP", signature: "CURRENT_TIMESTAMP", returnType: "TIMESTAMP", description: "Current timestamp", category: "date_time" },
  { name: "NOW", signature: "NOW()", returnType: "TIMESTAMP", description: "Current timestamp", category: "date_time" },
  { name: "DATE_PART", signature: "DATE_PART(part, date)", returnType: "INTEGER", description: "Extract date part (year, month, etc.)", category: "date_time" },
  { name: "DATE_TRUNC", signature: "DATE_TRUNC(part, date)", returnType: "TIMESTAMP", description: "Truncate to date part", category: "date_time" },
  { name: "DATE_DIFF", signature: "DATE_DIFF(part, start, end)", returnType: "BIGINT", description: "Difference between dates", category: "date_time" },
  { name: "DATE_ADD", signature: "DATE_ADD(date, interval)", returnType: "TIMESTAMP", description: "Add interval to date", category: "date_time" },
  { name: "EXTRACT", signature: "EXTRACT(part FROM date)", returnType: "INTEGER", description: "Extract field from date/time", category: "date_time" },
  { name: "STRFTIME", signature: "STRFTIME(format, date)", returnType: "VARCHAR", description: "Format date as string", category: "date_time" },
  { name: "STRPTIME", signature: "STRPTIME(str, format)", returnType: "TIMESTAMP", description: "Parse string to timestamp", category: "date_time" },
  { name: "AGE", signature: "AGE(ts1, ts2)", returnType: "INTERVAL", description: "Interval between timestamps", category: "date_time" },
  { name: "EPOCH", signature: "EPOCH(ts)", returnType: "BIGINT", description: "Convert to Unix epoch seconds", category: "date_time" },

  // ── Conversion ──
  { name: "CAST", signature: "CAST(expr AS type)", returnType: "varies", description: "Convert to specified type", category: "conversion" },
  { name: "TRY_CAST", signature: "TRY_CAST(expr AS type)", returnType: "varies", description: "Cast or NULL on failure", category: "conversion" },
  { name: "TYPEOF", signature: "TYPEOF(expr)", returnType: "VARCHAR", description: "Return type name of expression", category: "conversion" },

  // ── Conditional ──
  { name: "COALESCE", signature: "COALESCE(a, b, ...)", returnType: "same", description: "First non-null argument", category: "conditional" },
  { name: "NULLIF", signature: "NULLIF(a, b)", returnType: "same", description: "NULL if a = b, else a", category: "conditional" },
  { name: "IF", signature: "IF(cond, then, else)", returnType: "same", description: "Conditional expression", category: "conditional" },
  { name: "IFNULL", signature: "IFNULL(expr, default)", returnType: "same", description: "Replace NULL with default", category: "conditional" },

  // ── List / Array ──
  { name: "LIST_VALUE", signature: "LIST_VALUE(a, b, ...)", returnType: "LIST", description: "Create list from values", category: "list" },
  { name: "LIST_EXTRACT", signature: "LIST_EXTRACT(list, index)", returnType: "same", description: "Get element from list", category: "list" },
  { name: "UNNEST", signature: "UNNEST(list)", returnType: "TABLE", description: "Expand list to rows", category: "list" },
  { name: "GENERATE_SERIES", signature: "GENERATE_SERIES(start, stop, step)", returnType: "TABLE", description: "Generate sequence of values", category: "list" },

  // ── Window ──
  { name: "ROW_NUMBER", signature: "ROW_NUMBER()", returnType: "BIGINT", description: "Sequential row number", category: "window" },
  { name: "RANK", signature: "RANK()", returnType: "BIGINT", description: "Rank with gaps", category: "window" },
  { name: "DENSE_RANK", signature: "DENSE_RANK()", returnType: "BIGINT", description: "Rank without gaps", category: "window" },
  { name: "NTILE", signature: "NTILE(n)", returnType: "BIGINT", description: "Divide into n buckets", category: "window" },
  { name: "LAG", signature: "LAG(expr, offset, default)", returnType: "same", description: "Previous row value", category: "window" },
  { name: "LEAD", signature: "LEAD(expr, offset, default)", returnType: "same", description: "Next row value", category: "window" },
  { name: "FIRST_VALUE", signature: "FIRST_VALUE(expr)", returnType: "same", description: "First value in window", category: "window" },
  { name: "LAST_VALUE", signature: "LAST_VALUE(expr)", returnType: "same", description: "Last value in window", category: "window" },
  { name: "NTH_VALUE", signature: "NTH_VALUE(expr, n)", returnType: "same", description: "Nth value in window", category: "window" },
] as const;

/** Set of function names for quick lookup (case-insensitive). */
const FUNCTION_NAME_SET = new Set(SQL_FUNCTIONS.map(f => f.name.toUpperCase()));

/** Check if a word matches a known SQL function (case-insensitive). */
export function isSqlFunction(name: string): boolean {
  return FUNCTION_NAME_SET.has(name.toUpperCase());
}
