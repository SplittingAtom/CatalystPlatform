import { findHowTo } from "@/lib/howto";

/** One how-to guide as raw markdown (for agents inside containers). */
export async function GET(
  _req: Request,
  { params }: { params: Promise<{ slug: string }> },
) {
  const { slug } = await params;
  const doc = findHowTo(slug);
  if (!doc) {
    return new Response("not found\n", { status: 404,
      headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }
  return new Response(doc.body + "\n", {
    headers: { "Content-Type": "text/markdown; charset=utf-8" },
  });
}
