package tools

import (
	"encoding/json"
	"testing"
)

func schemaOf(t *testing.T, name string) map[string]any {
	t.Helper()
	for _, tool := range listTools(t) {
		if tool.Name == name {
			raw, _ := json.Marshal(tool.InputSchema)
			var m map[string]any
			_ = json.Unmarshal(raw, &m)
			return m
		}
	}
	t.Fatalf("no tool %s", name)
	return nil
}

func TestSchemasIgnoreUnknownArgumentsLikePython(t *testing.T) {
	for _, tool := range listTools(t) {
		raw, _ := json.Marshal(tool.InputSchema)
		var m map[string]any
		_ = json.Unmarshal(raw, &m)
		if ap, ok := m["additionalProperties"]; ok && ap == false {
			t.Errorf("%s rejects unknown arguments", tool.Name)
		}
	}
}

func TestRequiredListsAreNotNullable(t *testing.T) {
	props := schemaOf(t, "subscribe_webhook")["properties"].(map[string]any)
	if got := props["streams"].(map[string]any)["type"]; got != "array" {
		t.Errorf("streams type = %v, want array", got)
	}
	if got := props["event_types"].(map[string]any)["type"]; got == "array" {
		t.Errorf("optional event_types lost its null: %v", got)
	}
}

func TestDefaultsAreAdvertised(t *testing.T) {
	cases := map[string]map[string]any{
		"poll_events":     {"cursor": "0", "limit": float64(100)},
		"read_group":      {"consumer": "default", "count": float64(10)},
		"query_event_log": {"limit": float64(100)},
		"publish_message": {"stream": "agents:messages", "event_type": "agent.message.posted"},
	}
	for tool, defaults := range cases {
		props := schemaOf(t, tool)["properties"].(map[string]any)
		for key, want := range defaults {
			if got := props[key].(map[string]any)["default"]; got != want {
				t.Errorf("%s.%s default = %v, want %v", tool, key, got, want)
			}
		}
	}
}
