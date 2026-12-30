package tools

import (
	"context"
	"net/http"
	"net/url"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// list_event_types (CAT-398) is Go-server only: the event catalog, so an agent
// can choose event types and filters without reading the docs.

const descListEventTypes = `List the event types the platform publishes, each with a description and the stream it arrives on.

Args:
    stream: Optional: only the types of this stream, e.g. "events:compute"
        (see list_streams).
    event_type: Optional: one type, e.g. "compute.application.failed". The
        answer then also has the JSON schema of the event's ` + "`data`" + ` and a
        sample event with made-up values.

audience says who receives an event: "stream_readers", "workspace_members"
(only members of the Workspace it belongs to) or "super_admins". can_read
says whether you may subscribe to the stream. A deprecated type names its
successor in replaced_by. Use the types here for poll_events' event_type and
subscribe_webhook's event_types.`

type listEventTypesArgs struct {
	Stream    *string `json:"stream,omitempty"`
	EventType *string `json:"event_type,omitempty"`
}

func registerEventCatalog(s *registrar, d Deps) {
	add(s, toolSpec{name: "list_event_types", description: descListEventTypes, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in listEventTypesArgs) (*mcp.CallToolResult, error) {
			q := url.Values{}
			if in.Stream != nil && *in.Stream != "" {
				q.Set("stream", *in.Stream)
			}
			if in.EventType != nil && *in.EventType != "" {
				q.Set("event_type", *in.EventType)
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/event-hub/catalog",
				Route: "/event-hub/catalog", Query: q})
		})
}
