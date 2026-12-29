package guard

import (
	"bytes"
	"context"
	"log/slog"
	"strings"
	"testing"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func connect(t *testing.T, server *mcp.Server) *mcp.ClientSession {
	t.Helper()
	st, ct := mcp.NewInMemoryTransports()
	if _, err := server.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cs.Close() })
	return cs
}

type limitArgs struct {
	Limit int `json:"limit,omitempty"`
}

// go-sdk v1.8.0 + jsonschema-go v0.4.3 panic ("assignment to entry in nil
// map") when arguments is null and the schema has defaults; the panic is on
// a goroutine net/http does not recover, so it would kill the process.
func TestNullArgumentsWithSchemaDefaultsDoNotPanic(t *testing.T) {
	server := mcp.NewServer(&mcp.Implementation{Name: "s", Version: "0"}, nil)
	Install(server, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))
	schema, _ := jsonschema.For[limitArgs](nil)
	schema.Properties["limit"].Default = []byte("100")
	var seen int
	mcp.AddTool(server, &mcp.Tool{Name: "t", InputSchema: schema},
		func(_ context.Context, _ *mcp.CallToolRequest, in limitArgs) (*mcp.CallToolResult, any, error) {
			seen = in.Limit
			return &mcp.CallToolResult{}, nil, nil
		})
	cs := connect(t, server)
	// A nil map marshals as "arguments": null (an untyped nil is omitted).
	if _, err := cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "t", Arguments: map[string]any(nil)}); err != nil {
		t.Fatalf("call with null arguments: %v", err)
	}
	if seen != 100 {
		t.Fatalf("default not applied: limit = %d", seen)
	}
}

func TestPanicsBecomeInternalErrors(t *testing.T) {
	var logs bytes.Buffer
	server := mcp.NewServer(&mcp.Implementation{Name: "s", Version: "0"}, nil)
	Install(server, slog.New(slog.NewJSONHandler(&logs, nil)))
	server.AddTool(&mcp.Tool{Name: "boom", InputSchema: map[string]any{"type": "object"}},
		func(context.Context, *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
			panic("secret-argument-value")
		})
	cs := connect(t, server)
	_, err := cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "boom", Arguments: map[string]any{}})
	if err == nil || !strings.Contains(err.Error(), "internal error") {
		t.Fatalf("err = %v, want internal error", err)
	}
	if strings.Contains(logs.String(), "secret-argument-value") || strings.Contains(err.Error(), "secret-argument-value") {
		t.Fatalf("panic value leaked: log=%s err=%v", logs.String(), err)
	}
	if !strings.Contains(logs.String(), "tools/call") {
		t.Fatalf("panic not logged with its method: %s", logs.String())
	}
}

func TestUndeclaredCapabilityMethodsAreNotFound(t *testing.T) {
	server := mcp.NewServer(&mcp.Implementation{Name: "s", Version: "0"}, nil)
	Install(server, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))
	cs := connect(t, server)
	if _, err := cs.ListPrompts(context.Background(), nil); err == nil || !strings.Contains(err.Error(), "method not found") {
		t.Fatalf("prompts/list err = %v, want method not found", err)
	}
	if _, err := cs.GetPrompt(context.Background(), &mcp.GetPromptParams{Name: "x"}); err == nil || !strings.Contains(err.Error(), "method not found") {
		t.Fatalf("prompts/get err = %v, want method not found", err)
	}
	if err := cs.SetLoggingLevel(context.Background(), &mcp.SetLoggingLevelParams{Level: "debug"}); err == nil || !strings.Contains(err.Error(), "method not found") {
		t.Fatalf("logging/setLevel err = %v, want method not found", err)
	}
	// ping left the protocol in 2026-07-28 and go-sdk v1.9's client refuses to
	// send it on a session of that version, so the legacy check needs a
	// session negotiated at an older one.
	st, ct := mcp.NewInMemoryTransports()
	if _, err := server.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	legacy, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(
		context.Background(), ct, &mcp.ClientSessionOptions{ProtocolVersion: "2025-11-25"})
	if err != nil {
		t.Fatal(err)
	}
	defer legacy.Close()
	if err := legacy.Ping(context.Background(), nil); err != nil {
		t.Fatalf("legacy ping refused: %v", err)
	}
}
