// Command mcp-probe is the gate-evidence client for catalyst-mcp: it connects
// at a chosen protocol version, lists the tools and makes one call, printing
// a JSON summary. The credential comes from $MCP_PROBE_KEY and is sent as
// Authorization: Bearer (as Kobe's proxy sends keys); it is never printed.
//
//	MCP_PROBE_KEY=pk_live_… go run ./cmd/mcp-probe -url http://127.0.0.1:18819/mcp \
//	    -version 2026-07-28 -tool list_namespaces
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"os"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type summary struct {
	Endpoint          string              `json:"endpoint"`
	RequestedVersion  string              `json:"requested_version"`
	NegotiatedVersion string              `json:"negotiated_version"`
	ServerInfo        *mcp.Implementation `json:"server_info"`
	ToolCount         int                 `json:"tool_count"`
	Tools             []string            `json:"tools"`
	Call              string              `json:"call"`
	CallIsError       bool                `json:"call_is_error"`
	CallStructured    json.RawMessage     `json:"call_structured_preview"`
	ElapsedMs         int64               `json:"elapsed_ms"`
}

type bearer struct{ key string }

func (b bearer) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	if b.key != "" {
		r.Header.Set("Authorization", "Bearer "+b.key)
	}
	return http.DefaultTransport.RoundTrip(r)
}

const previewBytes = 300

func main() {
	url := flag.String("url", "http://127.0.0.1:8819/mcp", "MCP endpoint")
	version := flag.String("version", "2026-07-28", "protocol version to request")
	tool := flag.String("tool", "list_namespaces", "tool to call")
	args := flag.String("args", "{}", "tool arguments as JSON")
	flag.Parse()
	if err := run(*url, *version, *tool, *args); err != nil {
		fmt.Fprintln(os.Stderr, "probe:", err)
		os.Exit(1)
	}
}

func run(url, version, tool, rawArgs string) error {
	start := time.Now()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	var arguments map[string]any
	if err := json.Unmarshal([]byte(rawArgs), &arguments); err != nil {
		return fmt.Errorf("-args: %w", err)
	}
	transport := &mcp.StreamableClientTransport{
		Endpoint:   url,
		HTTPClient: &http.Client{Transport: bearer{key: os.Getenv("MCP_PROBE_KEY")}},
	}
	client := mcp.NewClient(&mcp.Implementation{Name: "catalyst-mcp-probe", Version: "1"}, nil)
	cs, err := client.Connect(ctx, transport, &mcp.ClientSessionOptions{ProtocolVersion: version})
	if err != nil {
		return fmt.Errorf("connect: %w", err)
	}
	defer cs.Close()

	listed, err := cs.ListTools(ctx, nil)
	if err != nil {
		return fmt.Errorf("tools/list: %w", err)
	}
	out := summary{Endpoint: url, RequestedVersion: version, NegotiatedVersion: cs.InitializeResult().ProtocolVersion,
		ServerInfo: cs.InitializeResult().ServerInfo, ToolCount: len(listed.Tools), Call: tool}
	for _, t := range listed.Tools {
		out.Tools = append(out.Tools, t.Name)
	}
	res, err := cs.CallTool(ctx, &mcp.CallToolParams{Name: tool, Arguments: arguments})
	if err != nil {
		return fmt.Errorf("tools/call %s: %w", tool, err)
	}
	out.CallIsError = res.IsError
	structured, _ := json.Marshal(res.StructuredContent)
	if len(structured) > previewBytes {
		structured, _ = json.Marshal(string(structured[:previewBytes]) + "…")
	}
	out.CallStructured = structured
	out.ElapsedMs = time.Since(start).Milliseconds()
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(out)
}
