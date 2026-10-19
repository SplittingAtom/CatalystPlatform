import { cellText, type Preview } from "./model";

/** Columnar result grid shared by the Explorer preview and Lake Query. */
export function Grid({ result, total }: { result: Preview; total?: number }) {
  const names = result.schema.map((c) => c.name);
  const rows = Array.from({ length: result.row_count }, (_, i) => i);
  if (result.row_count === 0) return <p class="muted">No rows.</p>;
  const shown = total !== undefined && total > result.row_count ? `first ${result.row_count} of ${total} rows` : `${result.row_count} rows shown`;
  return (
    <div class="grid-wrap">
      <table class="grid">
        <thead>
          <tr>{names.map((n) => <th key={n}>{n}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((i) => (
            <tr key={i}>{names.map((n) => <td key={n}>{cellText(result.data[n]?.[i])}</td>)}</tr>
          ))}
        </tbody>
      </table>
      <p class="muted small">{shown}</p>
    </div>
  );
}
