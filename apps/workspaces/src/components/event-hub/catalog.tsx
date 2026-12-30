"use client";

/** Every event type the platform publishes: what it means, its schema and a
 * sample. Below it, two ways to try a trigger: which recent events a filter
 * would have caught, and a sample sent to one of your own subscriptions. */

import { useEffect, useState } from "react";
import { BookOpen, FlaskConical, Search, Send } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, useToast } from "@catalyst/ui";
import { ageFrom } from "@/lib/age";
import {
  FILTER_KEYS, fieldRows, getCatalog, getEventType, groupByStream, listSubscriptions, sendTestEvent,
  subscriptionLabel, testableSubscriptions, tryFilter,
  type EventTypeDetail, type EventTypeSummary, type SubjectFilters, type Subscription, type TrialResult,
} from "@/lib/event-hub";

const INPUT = "w-full rounded-md border bg-background px-2 py-1.5 text-sm";
const BUTTON = "inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50";

const AUDIENCE: Record<EventTypeSummary["audience"], string> = {
  stream_readers: "everybody who may read the stream",
  workspace_members: "members of the Workspace it belongs to",
  super_admins: "super admins only",
};
const FILTER_LABELS: Record<(typeof FILTER_KEYS)[number], string> = {
  subject_identifier: "Subject",
  subject_catalog: "Catalog",
  subject_namespace: "Namespace",
  subject_type: "Subject type",
};
const WINDOWS = [{ hours: 1, label: "Last hour" }, { hours: 24, label: "Last 24 hours" }, { hours: 168, label: "Last 7 days" }];

export function Catalog() {
  const [entries, setEntries] = useState<EventTypeSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<EventTypeDetail | null>(null);

  useEffect(() => {
    getCatalog().then(setEntries).catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    if (!selected) return undefined;
    let current = true;
    setDetail(null);
    getEventType(selected)
      .then((d) => { if (current) { setDetail(d); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [selected]);

  const groups = groupByStream(entries ?? [], query);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[320px_minmax(0,1fr)] gap-4 items-start">
      <Card className="py-0 gap-0 overflow-hidden">
        <div className="relative px-3 py-2 border-b">
          <Search className="h-3.5 w-3.5 absolute left-5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search event types"
            placeholder="search event types…" className="w-full rounded-md border bg-card pl-7 pr-2 py-1 text-xs" />
        </div>
        <div className="max-h-[70vh] overflow-y-auto">
          {entries && groups.length === 0 && (
            <p className="px-3 py-4 text-sm text-muted-foreground">No event type matches.</p>
          )}
          {groups.map(([stream, types]) => (
            <section key={stream}>
              <h2 className="px-3 pt-3 pb-1 text-xs font-medium text-muted-foreground">
                {stream}{types.some((t) => !t.can_read) && " (you may not read this stream)"}
              </h2>
              <ul>
                {types.map((t) => (
                  <li key={t.event_type}>
                    <button onClick={() => setSelected(t.event_type)} title={t.description}
                      aria-current={selected === t.event_type || undefined}
                      className={`w-full px-3 py-1.5 text-left text-sm font-mono truncate hover:bg-secondary transition-colors ${
                        selected === t.event_type ? "bg-secondary font-medium" : ""
                      } ${t.deprecated ? "text-muted-foreground line-through" : ""}`}>
                      {t.event_type}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </Card>

      {error ? (
        <EmptyState icon={<BookOpen />} title="The catalog is not available" description={error} />
      ) : !detail ? (
        <EmptyState icon={<BookOpen />}
          title={selected || !entries ? "Loading…" : "Choose an event type"}
          description="Each type has a description, the schema of its data and a sample." />
      ) : (
        <div className="space-y-4 min-w-0">
          <EventTypeCard entry={detail} />
          {/* The key drops a result that belongs to another type. */}
          {detail.can_read && <FilterTrial key={`f-${detail.event_type}`} entry={detail} />}
          {detail.can_read && <TestEvent key={`t-${detail.event_type}`} entry={detail} />}
        </div>
      )}
    </div>
  );
}

export function EventTypeCard({ entry }: { entry: EventTypeDetail }) {
  const rows = fieldRows(entry.data_schema);
  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="font-mono break-all">{entry.event_type}</CardTitle>
        <CardDescription>{entry.description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {entry.replaced_by && (
          <p className="text-sm text-status-warning">
            Deprecated. Use <span className="font-mono">{entry.replaced_by}</span>.
          </p>
        )}
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted-foreground">Stream</dt><dd className="font-mono">{entry.stream}</dd>
          <dt className="text-muted-foreground">Received by</dt><dd>{AUDIENCE[entry.audience]}</dd>
          <dt className="text-muted-foreground">Subject</dt>
          <dd>{entry.subject.description} <span className="text-muted-foreground">({entry.subject.type})</span></dd>
        </dl>
        <div>
          <h3 className="text-sm font-medium mb-1">Data</h3>
          {rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">This event carries no data.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b text-left text-xs text-muted-foreground">
                    <th className="py-1 pr-4 font-medium">Field</th>
                    <th className="py-1 pr-4 font-medium">Type</th>
                    <th className="py-1 font-medium">Meaning</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((f) => (
                    <tr key={f.name} className="border-b last:border-0 align-top">
                      <td className="py-1 pr-4 font-mono">{f.name}</td>
                      <td className="py-1 pr-4 whitespace-nowrap">
                        {f.type}{f.optional && <span className="text-muted-foreground">, optional</span>}
                      </td>
                      <td className="py-1">{f.description}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        <details>
          <summary className="cursor-pointer text-sm font-medium">Sample event</summary>
          <pre className="mt-2 rounded-md border bg-background p-3 text-xs overflow-x-auto">
            {JSON.stringify(entry.sample, null, 2)}
          </pre>
        </details>
      </CardContent>
    </Card>
  );
}

function FilterTrial({ entry }: { entry: EventTypeSummary }) {
  const toast = useToast();
  const [filters, setFilters] = useState<SubjectFilters>({});
  const [hours, setHours] = useState(24);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TrialResult | null>(null);

  const run = async () => {
    setBusy(true);
    try {
      setResult(await tryFilter(entry.stream, entry.event_type, filters, hours));
    } catch (e) {
      setResult(null);
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2">Try a filter</CardTitle>
        <CardDescription>
          See which recent {entry.event_type} events a subscription would have received. Leave a field empty to
          match everything; * stands for any text.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); run(); }}>
          {FILTER_KEYS.map((key) => (
            <label key={key} className="block text-xs">
              <span className="block text-muted-foreground mb-1">{FILTER_LABELS[key]}</span>
              <input value={filters[key] ?? ""} className={`${INPUT} font-mono`}
                onChange={(e) => setFilters((f) => ({ ...f, [key]: e.target.value }))} />
            </label>
          ))}
          <label className="block text-xs">
            <span className="block text-muted-foreground mb-1">Period</span>
            <select value={hours} onChange={(e) => setHours(Number(e.target.value))} className={INPUT}>
              {WINDOWS.map((w) => <option key={w.hours} value={w.hours}>{w.label}</option>)}
            </select>
          </label>
          <div className="flex items-end">
            <button type="submit" disabled={busy} className={BUTTON}>
              <FlaskConical className="h-3.5 w-3.5" /> {busy ? "Looking…" : "Show matches"}
            </button>
          </div>
        </form>
        {result && <TrialMatches result={result} />}
      </CardContent>
    </Card>
  );
}

export function TrialMatches({ result }: { result: TrialResult }) {
  const [stream] = result.streams;
  return (
    <div className="space-y-2 text-sm" aria-live="polite">
      <p>
        {result.matched} of {result.considered} recent events you can see on {stream.stream} would have matched.
        {!stream.complete && ` Only the newest ${stream.considered} were checked.`}
        {result.matched > result.events.length && ` The newest ${result.events.length} are shown.`}
      </p>
      {result.events.length > 0 && (
        <ul className="divide-y border-t">
          {result.events.map((e) => (
            <li key={e.entry_id} className="flex flex-wrap gap-x-3 py-1.5">
              <span className="font-mono break-all">{e.subject?.identifier || e.entry_id}</span>
              <span className="ml-auto text-xs text-muted-foreground" title={e.timestamp ?? ""}>
                {e.timestamp ? ageFrom(e.timestamp) || "just now" : "—"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TestEvent({ entry }: { entry: EventTypeSummary }) {
  const toast = useToast();
  const [subs, setSubs] = useState<Subscription[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    listSubscriptions()
      .then((all) => setSubs(testableSubscriptions(all, entry)))
      .catch((e: Error) => setError(e.message));
  }, [entry]);

  const target = subs?.find((s) => s.id === chosen) ?? subs?.[0];

  const send = async () => {
    if (!target) return;
    setBusy(true);
    try {
      const sent = await sendTestEvent(target.id, entry.event_type);
      const where = target.delivery === "webhook"
        ? "It will be posted to the webhook shortly." : "The group gets it with its next read.";
      toast.success(`Test event sent. ${where}${
        sent.passes_filters ? "" : " A real event like this sample would not pass the subscription's filters."}`);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2">Send a test event</CardTitle>
        <CardDescription>
          Sends the sample to one of your own subscriptions, marked as a test. Nobody else receives it, but
          whatever is connected to that subscription will act on it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {error ? (
          <p className="text-sm text-status-error">Your subscriptions could not be loaded: {error}</p>
        ) : !subs ? (
          <p className="text-sm text-muted-foreground">Loading your subscriptions…</p>
        ) : !target ? (
          <p className="text-sm text-muted-foreground">
            You have no active webhook or consumer group subscription that receives this type.
          </p>
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <label className="block text-xs flex-1 min-w-[240px]">
              <span className="block text-muted-foreground mb-1">Subscription</span>
              <select value={target.id} onChange={(e) => setChosen(e.target.value)} className={INPUT}>
                {subs.map((s) => <option key={s.id} value={s.id}>{subscriptionLabel(s)}</option>)}
              </select>
            </label>
            <button onClick={send} disabled={busy} className={BUTTON}>
              <Send className="h-3.5 w-3.5" /> {busy ? "Sending…" : "Send test event"}
            </button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
