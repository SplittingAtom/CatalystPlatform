package foundrytools

import (
	"context"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// F0 ships the server with no tools; the groups land in F1/F2/F4.
func TestRegisterAddsNoToolsYet(t *testing.T) {
	server := mcp.NewServer(&mcp.Implementation{Name: "foundry", Version: "test"},
		&mcp.ServerOptions{Capabilities: &mcp.ServerCapabilities{Tools: &mcp.ToolCapabilities{}}})
	if names := Register(server, Deps{EnableMutations: true, LogTailLines: 500, LogMaxBytes: 1 << 18}); len(names) != 0 {
		t.Fatalf("Register returned %v, want no tools", names)
	}
	st, ct := mcp.NewInMemoryTransports()
	if _, err := server.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer cs.Close()
	res, err := cs.ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Tools) != 0 {
		t.Fatalf("tools/list = %+v, want empty", res.Tools)
	}
}
