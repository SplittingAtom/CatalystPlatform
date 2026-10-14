import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AGENTS_SUBNAV, AgentsSubnav } from "@/components/agents/agents-subnav";
import { SessionView } from "@/components/agents/session-view";

describe("AgentsSubnav", () => {
  it("shows one labeled link per Agents surface and marks the active one", () => {
    const html = renderToStaticMarkup(<AgentsSubnav active="skills" />);
    for (const { label, href } of AGENTS_SUBNAV) {
      expect(html).toContain(`href="${href}"`);
      expect(html).toContain(`</svg> ${label}</a>`);
    }
    expect(html.match(/aria-current="page"/g)).toHaveLength(1);
    expect(html).toMatch(/href="\/agents\/skills"[^>]*aria-current="page"/);
    expect(AGENTS_SUBNAV.map((i) => i.label)).toEqual(["Chat", "Agents", "Skills", "Connections", "Memory", "Settings"]);
  });
});

describe("SessionView quick links", () => {
  it("offers the agent and skill editors before any session is open", () => {
    const html = renderToStaticMarkup(<SessionView agent={null} sessionId={null} loading={false} />);
    expect(html).toContain('href="/agents/editor"');
    expect(html).toContain('href="/agents/skills"');
    expect(renderToStaticMarkup(<SessionView agent={null} sessionId="s1" loading={true} />)).not.toContain("/agents/editor");
  });
});
