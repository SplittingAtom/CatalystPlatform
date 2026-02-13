import type { ApiHintRequest } from "@/types/api-hint";

const PYTHON_API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const RUST_API_URL =
  process.env.NEXT_PUBLIC_RUST_API_URL || "http://localhost:8817";

export function generateCurl(request: ApiHintRequest): string {
  const baseUrl =
    request.server === "rust" ? RUST_API_URL : PYTHON_API_URL;

  let url = `${baseUrl}${request.path}`;

  if (request.queryParams) {
    const params = new URLSearchParams(request.queryParams).toString();
    if (params) {
      url += `?${params}`;
    }
  }

  const parts: string[] = [`curl -X ${request.method} '${url}'`];

  parts.push(`  -H 'Content-Type: application/json'`);
  parts.push(`  -H 'Authorization: Bearer <YOUR_TOKEN>'`);

  if (request.headers) {
    for (const [key, value] of Object.entries(request.headers)) {
      if (
        key.toLowerCase() !== "content-type" &&
        key.toLowerCase() !== "authorization"
      ) {
        parts.push(`  -H '${key}: ${value}'`);
      }
    }
  }

  if (request.body && Object.keys(request.body).length > 0) {
    const json = JSON.stringify(request.body, null, 2);
    parts.push(`  -d '${json}'`);
  }

  return parts.join(" \\\n");
}
