import { describe, expect, it } from "vitest";
import { inProject, toWorkload } from "./workload";

const workload = (project_ref: string | null, type = "application") =>
  toWorkload({ id: "r", slug: "r", name: "acme-foobar--dev", status: "ready", type, project_ref } as never);

describe("inProject", () => {
  it("goes by the stored reference, not by the name", () => {
    expect(inProject(workload("acme/foobar"), "acme", "foobar")).toBe(true);
    expect(inProject(workload("Acme/FooBar"), "acme", "foobar")).toBe(true);
    expect(inProject(workload("acme/foobar"), "acme", "foo")).toBe(false);
    expect(inProject(workload(null), "acme", "foobar")).toBe(false);
  });
  it("leaves out the containers of served models", () => {
    expect(inProject(workload("acme/foobar", "model"), "acme", "foobar")).toBe(false);
  });
});
