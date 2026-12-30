import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { EventTypeCard, TrialMatches } from "@/components/event-hub/catalog";
import {
  fieldRows, groupByStream, testableSubscriptions,
  type EventTypeDetail, type Subscription,
} from "@/lib/event-hub";

const ENTRY: EventTypeDetail = {
  event_type: "serving.deployment.failed", stream: "events:serving", description: "A deploy did not finish.",
  audience: "workspace_members", deprecated: false, replaced_by: null, can_read: true,
  source: "serving", published_by: "platform", subject: { type: "model_deployment", description: "Id of the deployment" },
  data_schema: {
    properties: {
      error: { type: "string", description: "What went wrong" },
      keys: { type: ["array", "null"], items: { type: "string" }, description: "Names" },
    },
    required: ["error"],
  },
  sample: { event_type: "serving.deployment.failed", data: { error: "The container did not start." } },
};

const sub = (over: Partial<Subscription>): Subscription => ({
  id: "1", delivery: "consumer_group", streams: ["events:serving"], event_types: null,
  webhook_url: null, consumer_group: "g", is_active: true, ...over,
});

describe("event catalog", () => {
  test("schema becomes rows", () => {
    expect(fieldRows(ENTRY.data_schema)).toEqual([
      { name: "error", type: "string", optional: false, description: "What went wrong" },
      { name: "keys", type: "string[] or null", optional: true, description: "Names" },
    ]);
  });

  test("search looks at type, stream and description", () => {
    const other = { ...ENTRY, event_type: "query.failed", stream: "events:query", description: "A query failed." };
    expect(groupByStream([ENTRY, other], "").map(([s]) => s)).toEqual(["events:query", "events:serving"]);
    expect(groupByStream([ENTRY, other], "DEPLOY").map(([s]) => s)).toEqual(["events:serving"]);
    expect(groupByStream([ENTRY, other], "nothing")).toEqual([]);
  });

  test("a type shows description, schema and sample", () => {
    const html = renderToStaticMarkup(<EventTypeCard entry={ENTRY} />);
    for (const text of ["A deploy did not finish.", "What went wrong", "The container did not start.",
      "members of the Workspace it belongs to"]) expect(html).toContain(text);
    expect(html).not.toContain("Deprecated");
    expect(renderToStaticMarkup(<EventTypeCard entry={{ ...ENTRY, replaced_by: "x.new" }} />)).toContain("x.new");
  });

  test("a trial says what it covered", () => {
    const html = renderToStaticMarkup(<TrialMatches result={{
      hours: 24, considered: 9, matched: 2, events: [{ entry_id: "1-0", stream: "events:serving", subject: { identifier: "d1" } }],
      streams: [{ stream: "events:serving", considered: 9, matched: 2, complete: false }],
    }} />);
    expect(html).toContain("2 of 9 recent events you can see");
    expect(html).toContain("Only the newest 9 were checked");
    expect(html).toContain("The newest 1 are shown");
  });

  test("only subscriptions that can receive the type are offered", () => {
    const ok = [
      sub({ id: "a" }), sub({ id: "b", event_types: ["serving.deployment.failed"] }),
      sub({ id: "c", streams: ["events:all"] }), sub({ id: "d", delivery: "webhook" }),
    ];
    const no = [
      sub({ id: "e", is_active: false }), sub({ id: "f", delivery: "sse" }), sub({ id: "g", streams: ["events:query"] }),
      sub({ id: "h", event_types: ["serving.key.created"] }), sub({ id: "i", delivery: "webhook", streams: ["events:all"] }),
    ];
    expect(testableSubscriptions([...ok, ...no], ENTRY).map((s) => s.id)).toEqual(["a", "b", "c", "d"]);
  });
});
