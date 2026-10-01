/**
 * Incremental Server-Sent-Events parser for the Agent Protocol streams
 * (spec fc2ee8af D3). Feed it raw chunks; it returns completed events.
 *
 * Pure and allocation-light: no DOM, no fetch — the hook that reads the
 * response body owns the I/O. Comments (`: keepalive`) are dropped, CRLF is
 * tolerated, multi-line `data:` is joined with "\n", and a non-JSON payload
 * is surfaced as `{ raw }` instead of throwing.
 */

export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

export interface SseParser {
  feed: (chunk: string) => SseEvent[];
  /** Flush an event left open when the stream closes without its blank line. */
  end: () => SseEvent[];
}

function parsePayload(raw: string): Record<string, unknown> {
  if (raw === "") return {};
  try {
    const parsed: unknown = JSON.parse(raw);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : { value: parsed };
  } catch {
    return { raw };
  }
}

export function createSseParser(): SseParser {
  let buffer = "";
  let event: string | null = null;
  let data: string[] = [];

  const flush = (out: SseEvent[]) => {
    if (event !== null || data.length > 0) {
      out.push({ event: event ?? "message", data: parsePayload(data.join("\n")) });
    }
    event = null;
    data = [];
  };

  return {
    feed(chunk: string): SseEvent[] {
      buffer += chunk;
      const out: SseEvent[] = [];
      let nl = buffer.indexOf("\n");
      while (nl !== -1) {
        const line = buffer.slice(0, nl).replace(/\r$/, "");
        buffer = buffer.slice(nl + 1);
        if (line === "") flush(out);
        else if (line.startsWith(":")) {
          /* comment / keepalive */
        } else if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data = [...data, line.slice(5).replace(/^ /, "")];
        nl = buffer.indexOf("\n");
      }
      return out;
    },
    end(): SseEvent[] {
      const out: SseEvent[] = [];
      if (buffer !== "") {
        const line = buffer.replace(/\r$/, "");
        buffer = "";
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data = [...data, line.slice(5).replace(/^ /, "")];
      }
      flush(out);
      return out;
    },
  };
}
