import { describe, expect, test } from "vitest";
import { definitionToDraft, draftToPayload, emptyDraft, forkDraft, isDirty, validateDraft, type AgentDraft } from "@/lib/agent-editor";

const ALIASES = ["catalyst/code", "catalyst/fast", "catalyst/reasoning"];
const good: AgentDraft = { ...emptyDraft(), slug: "lake-helper", name: "Lake Helper", description: "helps", model: "catalyst/code", prompt: "Be terse." };

describe("validateDraft (mirrors AgentFrontmatter + DefinitionIn)", () => {
  test("a good draft has no errors", () => {
    expect(validateDraft(good, ALIASES)).toEqual({});
  });
  test("every invalid field is reported inline, before any request", () => {
    const errors = validateDraft({
      ...good, slug: "Bad Slug!", name: "", description: "d".repeat(2001), model: "catalyst/nope",
      skills: "ok-skill, bad skill", mcpServers: "srv:1, ???", toolsAllow: Array.from({ length: 201 }, (_, i) => `t${i}`).join("\n"), toolsDeny: "", approval: "bypass" as never,
      icon: "i".repeat(65), prompt: "p".repeat(100_001),
    }, ALIASES);
    expect(Object.keys(errors).sort()).toEqual(["approval", "description", "icon", "mcpServers", "model", "name", "prompt", "skills", "slug", "toolsAllow"]);
    expect(errors.model).toContain("catalyst/nope");
    expect(errors.slug).toMatch(/lowercase/);
  });
  test("tool globs split on newlines only (commas are glob syntax) and have no per-glob cap", () => {
    const d = { ...good, toolsAllow: "read_{a,b}\nmcp__catalyst__*", toolsDeny: "x".repeat(400) };
    expect(validateDraft(d, ALIASES)).toEqual({});
    expect(draftToPayload(d).frontmatter).toMatchObject({ tools: { allow: ["read_{a,b}", "mcp__catalyst__*"], deny: ["x".repeat(400)] } });
  });
  test("validation judges the trimmed values the payload will send", () => {
    expect(validateDraft({ ...good, name: "n".repeat(120) + " ", model: " catalyst/code " }, ALIASES)).toEqual({});
    expect(validateDraft({ ...good, name: "   " }, ALIASES).name).toBeDefined();
  });
  test("isDirty compares drafts field by field", () => {
    expect(isDirty(good, { ...good })).toBe(false);
    expect(isDirty(good, { ...good, prompt: "changed" })).toBe(true);
  });

  test("the model is only checked against the catalog when the catalog is known", () => {
    expect(validateDraft({ ...good, model: "catalyst/whatever" }, null)).toEqual({});
    expect(validateDraft({ ...good, model: "" }, null).model).toBeDefined();
  });
});

describe("skills_mode", () => {
  test("exclusive round-trips through the payload and back", () => {
    const p = draftToPayload({ ...good, skills: "lake-recipes", skillsExclusive: true });
    expect(p.frontmatter).toMatchObject({ skills: ["lake-recipes"], skills_mode: "exclusive" });
    expect(draftToPayload({ ...good, skillsExclusive: false }).frontmatter).not.toHaveProperty("skills_mode");
    expect(definitionToDraft({ slug: "x", frontmatter: { name: "X", skills_mode: "exclusive" } }).skillsExclusive).toBe(true);
  });
});

describe("draft ↔ payload ↔ definition", () => {
  test("draftToPayload emits the DefinitionIn shape (frontmatter + system_prompt), lists split and trimmed", () => {
    const p = draftToPayload({ ...good, skills: " a, b ,", mcpServers: "", toolsAllow: "read\nglob", toolsDeny: "bash", icon: "" });
    expect(p).toEqual({
      slug: "lake-helper",
      frontmatter: { name: "Lake Helper", description: "helps", model: "catalyst/code", skills: ["a", "b"], mcp_servers: [], tools: { allow: ["read", "glob"], deny: ["bash"] }, approval: "ask-on-write", icon: null },
      system_prompt: "Be terse.",
    });
  });
  test("definitionToDraft round-trips a published definition; forkDraft derives a personal copy", () => {
    const def = { id: "d1", scope: "gallery" as const, slug: "lake-analyst", version: 2,
      frontmatter: { name: "Lake Analyst", description: "x", model: "catalyst/reasoning", skills: ["sql"], mcp_servers: ["catalyst"], tools: { allow: ["mcp__catalyst__*"], deny: [] }, approval: "ask-all", icon: "🧪" },
      system_prompt: "You analyse.", markdown: "---\n…" };
    const d = definitionToDraft(def);
    expect(d).toMatchObject({ slug: "lake-analyst", name: "Lake Analyst", model: "catalyst/reasoning", skills: "sql", mcpServers: "catalyst", toolsAllow: "mcp__catalyst__*", toolsDeny: "", approval: "ask-all", icon: "🧪", prompt: "You analyse." });
    const f = forkDraft(def, "g2u01");
    expect(f.slug).toBe("lake-analyst-g2u01");
    expect(f.name).toBe("Lake Analyst (g2u01)");
    expect(validateDraft(f, ALIASES)).toEqual({});
  });
});
