package proxy

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// Call runs one tool's upstream request with the credential of the MCP HTTP
// request behind req and converts the outcome: API statuses become tool
// results, proxy failures become JSON-RPC errors.
func (c *Client) Call(ctx context.Context, req *mcp.CallToolRequest, upstream Request) (*mcp.CallToolResult, error) {
	cred, err := credentialOf(req)
	if err != nil {
		// The HTTP middleware rejects these first; this is the fail-closed backstop.
		return nil, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: err.Error()}
	}
	upstream.origin = originOf(req, upstream.Method)
	resp, err := c.Do(ctx, cred, upstream)
	if err != nil {
		var pe *Error
		if errors.As(err, &pe) {
			return nil, pe.Wire()
		}
		return nil, err
	}
	return ToolResult(resp), nil
}

func credentialOf(req *mcp.CallToolRequest) (auth.Credential, error) {
	if req == nil || req.Extra == nil || req.Extra.Header == nil {
		return auth.Credential{}, nil
	}
	cred, _, err := auth.FromHeader(req.Extra.Header)
	return cred, err
}

// originHeaders are where an MCP client says which client, agent and
// conversation a call is for. Compute and serving store them with a deploy as
// what the caller reported (core/compute/deploy_origin.py) and bound them.
var originHeaders = []string{"X-Foundry-Client", "X-Foundry-Agent", "X-Foundry-Conversation"}

// originOf picks those headers from the MCP HTTP request, for calls that
// change something. Reads record nothing, so they carry nothing.
func originOf(req *mcp.CallToolRequest, method string) http.Header {
	if method == http.MethodGet || req == nil || req.Extra == nil {
		return nil
	}
	origin := http.Header{}
	for _, name := range originHeaders {
		if v := req.Extra.Header.Get(name); v != "" {
			origin.Set(name, v)
		}
	}
	return origin
}

// CallRaw runs one upstream request for a typed tool and returns the raw
// response; proxy failures and credential errors come back as JSON-RPC errors.
func (c *Client) CallRaw(ctx context.Context, req *mcp.CallToolRequest, upstream Request) (Response, error) {
	cred, err := credentialOf(req)
	if err != nil {
		return Response{}, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: err.Error()}
	}
	upstream.origin = originOf(req, upstream.Method)
	resp, err := c.Do(ctx, cred, upstream)
	if err != nil {
		var pe *Error
		if errors.As(err, &pe) {
			return Response{}, pe.Wire()
		}
		return Response{}, err
	}
	return resp, nil
}

// CredentialKey is the SHA-256 of the request's credential (never the
// credential), for per-caller caches. Empty when there is none.
func CredentialKey(req *mcp.CallToolRequest) string {
	cred, err := credentialOf(req)
	if err != nil || cred.Secret() == "" {
		return ""
	}
	sum := sha256.Sum256([]byte(cred.Secret()))
	return hex.EncodeToString(sum[:])
}
