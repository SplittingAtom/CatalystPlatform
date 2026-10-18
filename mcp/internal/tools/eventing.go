package tools

import (
	"context"
	"encoding/json"
	"net/http"
	"net/url"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

type noArgs struct{}

type pollEventsArgs struct {
	Stream            string  `json:"stream"`
	Cursor            string  `json:"cursor,omitempty"`
	EventType         *string `json:"event_type,omitempty"`
	Limit             int     `json:"limit,omitempty"`
	SubjectType       *string `json:"subject_type,omitempty"`
	SubjectIdentifier *string `json:"subject_identifier,omitempty"`
	SubjectCatalog    *string `json:"subject_catalog,omitempty"`
	SubjectNamespace  *string `json:"subject_namespace,omitempty"`
}

type readGroupArgs struct {
	Stream   string `json:"stream"`
	Group    string `json:"group"`
	Consumer string `json:"consumer,omitempty"`
	Count    int    `json:"count,omitempty"`
}

type ackGroupArgs struct {
	Stream   string   `json:"stream"`
	Group    string   `json:"group"`
	EntryIDs []string `json:"entry_ids"`
}

type subscribeWebhookArgs struct {
	Streams       []string           `json:"streams"`
	WebhookURL    string             `json:"webhook_url"`
	EventTypes    *[]string          `json:"event_types,omitempty"`
	Filters       *map[string]string `json:"filters,omitempty"`
	WebhookSecret *string            `json:"webhook_secret,omitempty"`
}

// subscriptionBody keeps the Python body's key order.
type subscriptionBody struct {
	Delivery      string          `json:"delivery"`
	Streams       []string        `json:"streams"`
	WebhookURL    string          `json:"webhook_url"`
	Filters       json.RawMessage `json:"filters"`
	EventTypes    []string        `json:"event_types,omitempty"`
	WebhookSecret string          `json:"webhook_secret,omitempty"`
}

const (
	defaultCursor    = "0"
	defaultPollLimit = 100
	defaultConsumer  = "default"
	defaultReadCount = 10
)

func registerEventing(s *mcp.Server, d Deps) {
	add(s, toolSpec{name: "list_streams", description: descListStreams, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/event-hub/streams", Route: "/event-hub/streams"})
		})

	add(s, toolSpec{name: "poll_events", description: descPollEvents, annotations: readOnly(),
		defaults: map[string]any{"cursor": defaultCursor, "limit": defaultPollLimit}},
		func(ctx context.Context, req *mcp.CallToolRequest, in pollEventsArgs) (*mcp.CallToolResult, error) {
			p, err := path("stream", "event-hub", "streams", in.Stream, "events")
			if err != nil {
				return nil, err
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: p,
				Route: "/event-hub/streams/{stream}/events", Query: pollQuery(in)})
		})

	add(s, toolSpec{name: "read_group", description: descReadGroup, annotations: additive(),
		defaults: map[string]any{"consumer": defaultConsumer, "count": defaultReadCount}},
		func(ctx context.Context, req *mcp.CallToolRequest, in readGroupArgs) (*mcp.CallToolResult, error) {
			p, err := path("stream/group", "event-hub", "streams", in.Stream, "groups", in.Group, "read")
			if err != nil {
				return nil, err
			}
			q := url.Values{"consumer": {in.Consumer}, "count": {strconv.Itoa(in.Count)}}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: p,
				Route: "/event-hub/streams/{stream}/groups/{group}/read", Query: q})
		})

	add(s, toolSpec{name: "ack_group", description: descAckGroup, annotations: additive()},
		func(ctx context.Context, req *mcp.CallToolRequest, in ackGroupArgs) (*mcp.CallToolResult, error) {
			p, err := path("stream/group", "event-hub", "streams", in.Stream, "groups", in.Group, "ack")
			if err != nil {
				return nil, err
			}
			ids := in.EntryIDs
			if ids == nil {
				ids = []string{}
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: p,
				Route: "/event-hub/streams/{stream}/groups/{group}/ack", JSON: map[string][]string{"entry_ids": ids}})
		})

	add(s, toolSpec{name: "subscribe_webhook", description: descSubscribeWebhook, annotations: additive()},
		func(ctx context.Context, req *mcp.CallToolRequest, in subscribeWebhookArgs) (*mcp.CallToolResult, error) {
			body := subscriptionBody{
				Delivery:   "webhook",
				Streams:    in.Streams,
				WebhookURL: in.WebhookURL,
				Filters:    rawObject(req, "filters", emptyObject()),
			}
			if in.EventTypes != nil {
				body.EventTypes = *in.EventTypes
			}
			if in.WebhookSecret != nil {
				body.WebhookSecret = *in.WebhookSecret
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/event-hub/subscriptions",
				Route: "/event-hub/subscriptions", JSON: body})
		})
}

// pollQuery mirrors Python: cursor and limit always (absent arguments are
// filled from the schema defaults by the SDK; the API enforces 1 <= limit <= 1000), each subject_* and
// event_type only when truthy.
func pollQuery(in pollEventsArgs) url.Values {
	q := url.Values{
		"cursor": {in.Cursor},
		"limit":  {strconv.Itoa(in.Limit)},
	}
	optional := []struct {
		key   string
		value *string
	}{
		{"event_type", in.EventType},
		{"subject_type", in.SubjectType},
		{"subject_identifier", in.SubjectIdentifier},
		{"subject_catalog", in.SubjectCatalog},
		{"subject_namespace", in.SubjectNamespace},
	}
	for _, o := range optional {
		if o.value != nil && *o.value != "" {
			q.Set(o.key, *o.value)
		}
	}
	return q
}
