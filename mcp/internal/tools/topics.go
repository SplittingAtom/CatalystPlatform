package tools

import (
	"context"
	"encoding/json"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	defaultTopicStream    = "agents:messages"
	defaultTopicEventType = "agent.message.posted"
)

type publishMessageArgs struct {
	Topic     string         `json:"topic"`
	Data      map[string]any `json:"data"`
	Stream    string         `json:"stream,omitempty"`
	EventType string         `json:"event_type,omitempty"`
}

// publishBody keeps the Python body's key order.
type publishBody struct {
	Stream            string          `json:"stream"`
	EventType         string          `json:"event_type"`
	Source            string          `json:"source"`
	SubjectType       string          `json:"subject_type"`
	SubjectIdentifier string          `json:"subject_identifier"`
	Data              json.RawMessage `json:"data"`
}

func registerTopics(s *mcp.Server, d Deps) {
	add(s, toolSpec{name: "publish_message", description: descPublishMessage, annotations: additive(),
		defaults: map[string]any{"stream": defaultTopicStream, "event_type": defaultTopicEventType}},
		func(ctx context.Context, req *mcp.CallToolRequest, in publishMessageArgs) (*mcp.CallToolResult, error) {
			body := publishBody{
				Stream:            in.Stream,
				EventType:         in.EventType,
				Source:            "mcp",
				SubjectType:       "topic",
				SubjectIdentifier: in.Topic,
				Data:              rawObject(req, "data", emptyObject()),
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/event-hub/publish",
				Route: "/event-hub/publish", JSON: body})
		})
}
