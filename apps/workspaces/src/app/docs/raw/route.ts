import { HOWTOS } from "@/lib/howto";

/** Agent-facing index of the how-to guides, llms.txt style. */
export function GET() {
  const lines = [
    "# Catalyst Workspaces — how-to guides (raw markdown)",
    "#",
    "# One guide per line: slug<TAB>title. Fetch a guide at /docs/raw/{slug}",
    "",
    ...HOWTOS.map((h) => `${h.slug}\t${h.title}`),
    "",
  ];
  return new Response(lines.join("\n"), {
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}
