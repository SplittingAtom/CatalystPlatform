import { notFound } from "next/navigation";
import { BookOpen, ChevronRight } from "lucide-react";
import { Card, CardContent } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { HOWTOS, findHowTo } from "@/lib/howto";
import { renderMarkdown } from "@/lib/markdown";

export function generateStaticParams() {
  return HOWTOS.map((h) => ({ slug: h.slug }));
}

export default async function DocPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const doc = findHowTo(slug);
  if (!doc) notFound();

  return (
    <AppNav>
      <nav className="flex items-center gap-1 text-sm text-muted-foreground">
        <a href="/docs" className="hover:text-foreground hover:underline">How-to guides</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-foreground font-medium">{doc.title}</span>
      </nav>
      <Card>
        <CardContent>
          <div
            className="text-sm [&_h1]:text-xl [&_h1]:font-semibold [&_h1]:mb-3 [&_h2]:text-base [&_h2]:font-semibold [&_h2]:mt-4 [&_h2]:mb-1 [&_code]:bg-secondary [&_code]:px-1 [&_code]:rounded [&_ul]:list-disc [&_ul]:pl-5 [&_ul]:my-2 [&_a]:text-primary [&_.md-code]:bg-background/60 [&_.md-code]:border [&_.md-code]:rounded [&_.md-code]:p-3 [&_.md-code]:my-2 [&_.md-code]:overflow-auto [&_.md-code]:font-mono [&_.md-code]:text-xs [&_.md-code_code]:bg-transparent [&_.md-code_code]:p-0"
            dangerouslySetInnerHTML={{ __html: renderMarkdown(doc.body) }}
          />
        </CardContent>
      </Card>
      <p className="text-xs text-muted-foreground flex items-center gap-1.5">
        <BookOpen className="h-3.5 w-3.5" />
        Raw markdown: <code>GET /docs/raw/{doc.slug}</code>
      </p>
    </AppNav>
  );
}
