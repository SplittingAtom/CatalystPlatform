import { QIcon } from "./icons";
import { cellText, type Preview } from "../model";
import type { Filters, SortState } from "./table";

interface Props {
  result: Preview;
  rows: readonly number[];
  sort: SortState | null;
  filters: Filters;
  onSort: (column: string) => void;
  onFilter: (column: string, text: string) => void;
}

const FILTER_HINT = "Contains text, or >, >=, <, <=, =, != a value; null matches empty cells";

/** The results grid with click-to-sort headers and a filter box under every column (CAT-296). */
export function ResultsTable({ result, rows, sort, filters, onSort, onFilter }: Props) {
  const names = result.schema.map((c) => c.name);
  return (
    <div class="grid-wrap rt">
      <table class="grid">
        <thead>
          <tr>
            {names.map((n) => {
              const dir = sort?.column === n ? sort.dir : null;
              const label = dir === "asc" ? "ascending" : dir === "desc" ? "descending" : "not sorted";
              return (
                <th key={n} aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : "none"}>
                  <button type="button" class={`sort ${dir ? "on" : ""}`} aria-label={`Sort by ${n} (${label})`} onClick={() => onSort(n)}>
                    <span class="name">{n}</span>
                    <QIcon name={dir === "asc" ? "sortAsc" : dir === "desc" ? "sortDesc" : "sortNone"} title={label} />
                  </button>
                </th>
              );
            })}
          </tr>
          <tr class="filters">
            {names.map((n) => (
              <th key={n}>
                <input type="text" value={filters[n] ?? ""} aria-label={`Filter ${n}`} placeholder="Filter…" title={FILTER_HINT}
                  onInput={(e) => onFilter(n, (e.target as HTMLInputElement).value)} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((i) => (
            <tr key={i}>{names.map((n) => <td key={n}>{cellText(result.data[n]?.[i])}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && <p class="muted">{result.row_count === 0 ? "No rows." : "No rows match the filters."}</p>}
    </div>
  );
}
