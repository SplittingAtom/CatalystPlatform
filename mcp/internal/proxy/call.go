package proxy

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"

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

// CallRaw runs one upstream request for a typed tool and returns the raw
// response; proxy failures and credential errors come back as JSON-RPC errors.
func (c *Client) CallRaw(ctx context.Context, req *mcp.CallToolRequest, upstream Request) (Response, error) {
	cred, err := credentialOf(req)
	if err != nil {
		return Response{}, &jsonrpc.Error{Code: jsonrpc.CodeInvalidRequest, Message: err.Error()}
	}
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
