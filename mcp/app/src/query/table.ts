// Pure sort/filter model of Lake Query's results table (CAT-296). Works on row
// indices so the columnar result is never copied or mutated.
import { cellText, type Preview } from "../model";

export type SortDir = "asc" | "desc";
export interface SortState {
  column: string;
  dir: SortDir;
}
/** Filter text per column name; blank means no filter. */
export type Filters = Readonly<Record<string, string>>;
type Predicate = (v: unknown) => boolean;

/** A header click: asc, then desc, then off; another column starts at asc. */
export function nextSort(current: SortState | null, column: string): SortState | null {
  if (current?.column !== column) return { column, dir: "asc" };
  return current.dir === "asc" ? { column, dir: "desc" } : null;
}

/** A cell as a number when it is one (numbers, numeric strings such as decimals), else null. */
export function toNumber(v: unknown): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(v.trim())) {
    const n = Number(v);
    return Number.isFinite(n) ? n : null; // "1e999" overflows to Infinity: not a usable number
  }
  return null;
}

const isEmpty = (v: unknown): boolean => v === null || v === undefined;
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Ascending order of two cells: numbers numerically, text naturally, empty cells last. */
export function compareCells(a: unknown, b: unknown): number {
  if (isEmpty(a) || isEmpty(b)) return isEmpty(a) === isEmpty(b) ? 0 : isEmpty(a) ? 1 : -1;
  const na = toNumber(a);
  const nb = toNumber(b);
  if (na !== null && nb !== null) return na - nb;
  if (typeof a === "boolean" && typeof b === "boolean") return Number(a) - Number(b);
  return collator.compare(cellText(a), cellText(b));
}

const OPERATOR = /^(>=|<=|!=|=|>|<)\s*(.*)$/;

/**
 * A column filter as a predicate, or null when blank. Plain text matches as a
 * case-insensitive substring; `null` matches empty cells; `>, >=, <, <=, =, !=`
 * compare numerically when both sides are numbers, else as text.
 */
export function parseFilter(text: string): Predicate | null {
  const raw = text.trim();
  if (raw === "") return null;
  if (raw.toLowerCase() === "null") return isEmpty;
  const op = OPERATOR.exec(raw);
  if (!op) {
    const needle = raw.toLowerCase();
    return (v) => !isEmpty(v) && cellText(v).toLowerCase().includes(needle);
  }
  const [, sign, operand = ""] = op;
  const want = operand.trim().toLowerCase();
  if (want === "null" && (sign === "=" || sign === "!=")) return sign === "=" ? isEmpty : (v) => !isEmpty(v);
  const target = toNumber(operand);
  const ordered = sign !== "=" && sign !== "!=";
  return (v) => {
    if (isEmpty(v)) return sign === "!=";
    const n = toNumber(v);
    // A numeric bound (">5") only ever passes numbers; text is compared as text.
    if (ordered && target !== null && n === null) return false;
    const cmp = n !== null && target !== null ? n - target : collator.compare(cellText(v).toLowerCase(), want);
    switch (sign) {
      case ">": return cmp > 0;
      case ">=": return cmp >= 0;
      case "<": return cmp < 0;
      case "<=": return cmp <= 0;
      case "=": return cmp === 0;
      default: return cmp !== 0;
    }
  };
}

/** The row indices to show: every filter applied, then sorted (stable; empty cells last both ways). */
export function viewRows(result: Preview, filters: Filters, sort: SortState | null): number[] {
  const active = Object.entries(filters)
    .map(([col, text]) => [result.data[col] ?? [], parseFilter(text)] as const)
    .filter((f): f is readonly [unknown[], Predicate] => f[1] !== null);
  const rows = Array.from({ length: result.row_count }, (_, i) => i).filter((i) => active.every(([col, keep]) => keep(col[i])));
  if (!sort) return rows;
  const col = result.data[sort.column] ?? [];
  const sign = sort.dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const va = col[a];
    const vb = col[b];
    if (isEmpty(va) || isEmpty(vb)) return compareCells(va, vb); // empty last in both directions
    return sign * compareCells(va, vb) || a - b;
  });
}

/** The columns restricted to `rows`, in that order (what the chart draws). */
export function pickRows(result: Preview, rows: readonly number[]): Record<string, unknown[]> {
  return Object.fromEntries(result.schema.map((c) => [c.name, rows.map((i) => result.data[c.name]?.[i])]));
}
