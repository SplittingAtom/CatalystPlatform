export function formatTimestamp(ms: number | null | undefined): string {
  if (!ms) return "N/A";
  return new Date(ms).toLocaleString();
}

export function formatBytes(bytes: string | undefined): string {
  if (!bytes) return "N/A";
  const num = parseInt(bytes, 10);
  if (isNaN(num)) return bytes;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unitIndex = 0;
  let size = num;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }
  return `${size.toFixed(1)} ${units[unitIndex]}`;
}
