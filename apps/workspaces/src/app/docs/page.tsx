import { BookOpen, Bot } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { HOWTOS } from "@/lib/howto";

export const metadata = { title: "How-to guides — Catalyst Foundry" };

export default function DocsIndexPage() {
  return (
    <AppNav>
      <h1 className="text-2xl font-semibold flex items-center gap-2">
        <BookOpen className="h-6 w-6 text-primary" /> How-to guides
      </h1>
      <p className="text-sm text-muted-foreground">
        Short, task-oriented guides for working in Catalyst Foundry. Deeper
        material lives in the platform docs (<code>docs/workspaces/</code> in the repo).
      </p>
      <Card>
        <CardContent>
          <ul className="divide-y">
            {HOWTOS.map((h) => (
              <li key={h.slug}>
                <a href={`/docs/${h.slug}`}
                  className="flex items-center gap-2 px-2 py-2.5 text-sm rounded hover:bg-secondary/50">
                  <BookOpen className="h-4 w-4 text-muted-foreground" />
                  <span className="font-medium">{h.title}</span>
                  <span className="ml-auto text-xs text-muted-foreground font-mono">{h.slug}</span>
                </a>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bot className="h-4 w-4 text-primary" /> For agents
          </CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          Every guide is served as raw markdown: <code>GET /docs/raw</code> for the
          index, <code>GET /docs/raw/&#123;slug&#125;</code> for one guide — fetchable from
          inside any Foundry container.
        </CardContent>
      </Card>
    </AppNav>
  );
}
