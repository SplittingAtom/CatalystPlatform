import { describe, expect, it } from "vitest";
import type { RuntimeDTO } from "@/lib/api";
import { KNOWN_STREAMS } from "@/lib/event-hub";
import { HOWTOS } from "@/lib/howto";
import { toWorkload, toWorkloads, WORKLOAD_TYPES } from "@/lib/workload";

const dto = (id: string, type?: RuntimeDTO["type"]): RuntimeDTO =>
  ({ id, slug: id, name: id, status: "stopped", type }) as RuntimeDTO;

describe("the retired agent Runtime type", () => {
  it("is not offered as a Workload type", () => {
    expect(WORKLOAD_TYPES.map((t) => t.id)).toEqual(["development", "application", "model"]);
  });

  it("is dropped from the Workload list, keeping the other rows in order", () => {
    const rows = [dto("a", "development"), dto("b", "agent"), dto("c", "application"), dto("d")];
    expect(toWorkloads(rows).map((w) => [w.id, w.type])).toEqual([
      ["a", "development"], ["c", "application"], ["d", "development"],
    ]);
    expect(toWorkload(dto("b", "agent"))).toBeNull();
  });

  it("has no how-to guide and no Firehose stream left", () => {
    const slugs = HOWTOS.map((h) => h.slug);
    for (const gone of ["invoke-an-agent", "headless-agent-runtime", "event-driven-reactions"]) {
      expect(slugs).not.toContain(gone);
    }
    expect(KNOWN_STREAMS).not.toContain("agents:results");
    expect(KNOWN_STREAMS).toContain("events:all");
  });
});
