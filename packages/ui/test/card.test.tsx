import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
  Tile,
} from "../src/index";

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

/** Catalyst's shadcn Card surface, class-for-class (ui/src/components/ui/card.tsx before CAT-316). */
const CATALYST_CARD =
  "bg-card text-card-foreground flex flex-col gap-6 rounded-lg border border-border py-6 transition-[border-color,box-shadow] duration-300 hover:border-primary/20 hover:shadow-[0_0_20px_var(--glow-color)]";
const CARD_HOVER = "hover:border-primary/20 hover:shadow-[0_0_20px_var(--glow-color)]";

describe("Card family (CAT-316)", () => {
  test("Card renders the exact Catalyst surface classes and data-slot", () => {
    const out = html(<Card>body</Card>);
    expect(out).toBe(`<div data-slot="card" class="${CATALYST_CARD}">body</div>`);
  });

  test("Card merges overrides with later-wins semantics and forwards props", () => {
    const out = html(<Card className="py-4 gap-3" id="c1" />);
    expect(out).toContain('id="c1"');
    expect(out).toContain("py-4");
    expect(out).toContain("gap-3");
    expect(out).not.toContain("py-6");
    expect(out).not.toContain("gap-6");
  });

  test("sub-parts carry Catalyst's slots and spacing", () => {
    const out = html(
      <Card>
        <CardHeader>
          <CardTitle>Title</CardTitle>
          <CardDescription>Desc</CardDescription>
          <CardAction>act</CardAction>
        </CardHeader>
        <CardContent>content</CardContent>
        <CardFooter>foot</CardFooter>
      </Card>
    );
    for (const slot of ["card-header", "card-title", "card-description", "card-action", "card-content", "card-footer"]) {
      expect(out).toContain(`data-slot="${slot}"`);
    }
    expect(out).toContain('class="leading-none font-semibold tracking-wide"');
    expect(out).toContain('class="text-muted-foreground text-sm"');
    expect(out).toContain('data-slot="card-content" class="px-6"');
    expect(out).toContain("has-data-[slot=card-action]:grid-cols-[1fr_auto]");
  });
});

describe("Tile hover matches Catalyst cards (CAT-316)", () => {
  test("uses the Card hover and token border, not the louder glow-hover", () => {
    const out = html(<Tile title="CPU" value="42%" />);
    expect(out).toContain(CARD_HOVER);
    expect(out).toContain("border-border");
    expect(out).toContain("duration-300");
    expect(out).not.toContain("glow-hover");
  });
});

describe("Dialog surface constants match Catalyst's DialogContent/DialogOverlay (CAT-317)", () => {
  test("DIALOG_OVERLAY dims and blurs like Catalyst", async () => {
    const { DIALOG_OVERLAY } = await import("../src/index");
    expect(DIALOG_OVERLAY).toBe("fixed inset-0 z-50 bg-black/60 backdrop-blur-sm");
  });

  test("DIALOG_SURFACE is the card surface with the static 40px glow (no hover)", async () => {
    const { DIALOG_SURFACE } = await import("../src/index");
    expect(DIALOG_SURFACE).toBe(
      "bg-card text-card-foreground rounded-lg border border-border shadow-[0_0_40px_var(--glow-color)]"
    );
    expect(DIALOG_SURFACE).not.toContain("hover:");
  });
});

describe("CardTitle heading level (CAT-317)", () => {
  test("defaults to a div, exactly like Catalyst's shadcn CardTitle", () => {
    expect(html(<CardTitle>T</CardTitle>)).toBe(
      '<div data-slot="card-title" class="leading-none font-semibold tracking-wide">T</div>'
    );
  });

  test("renders a semantic heading via `as`, keeping slot and classes", () => {
    expect(html(<CardTitle as="h2" className="flex">T</CardTitle>)).toBe(
      '<h2 data-slot="card-title" class="leading-none font-semibold tracking-wide flex">T</h2>'
    );
    expect(html(<CardTitle as="h3">T</CardTitle>)).toMatch(/^<h3 data-slot="card-title"/);
  });
});
