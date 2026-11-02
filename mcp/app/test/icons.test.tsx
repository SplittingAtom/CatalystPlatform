import { cleanup, render } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { Icon } from "../src/icons";

afterEach(cleanup);

const FOLDER = "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9";
const TABLE_RECT = 'x="3" y="3" rx="2"';

describe("tree icons", () => {
  it("draws a catalog as a folder, a namespace as a database, a table as a table", () => {
    const catalog = render(<Icon name="catalog" title="Catalog" />).container.innerHTML;
    expect(catalog).toContain(FOLDER);
    expect(catalog).not.toContain("<ellipse");
    cleanup();
    const ns = render(<Icon name="namespace" title="Namespace" />).container.innerHTML;
    expect(ns).toContain("<ellipse");
    expect(ns).not.toContain(FOLDER);
    cleanup();
    expect(render(<Icon name="table" title="Table" />).container.innerHTML).toContain(TABLE_RECT);
  });
});
