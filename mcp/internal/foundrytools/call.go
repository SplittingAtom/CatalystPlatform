package foundrytools

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"regexp"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Argument rules. Every identifier a tool accepts is checked here before
// any upstream call, and a refusal is JSON-RPC -32602.
var (
	// workspaceRefPattern is a Forgejo organization slug as Foundry creates
	// them: lower case, starting with a letter or digit.
	workspaceRefPattern = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,99}$`)
	// repoRefPattern is a Forgejo repository name (case preserved).
	repoRefPattern = regexp.MustCompile(`^[A-Za-z0-9._-]{1,100}$`)
	// runtimeIDPattern is the canonical lower-case UUID compute issues
	// (contract §0.6: braces, urn: and upper case are refused, not repaired).
	runtimeIDPattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	// slugPattern is compute's Runtime slug (models/compute.py:421-425).
	slugPattern = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{1,62}$`)
)

func invalidParams(message string) error {
	return &jsonrpc.Error{Code: jsonrpc.CodeInvalidParams, Message: message}
}

func checkWorkspaceRef(s string) error {
	if !workspaceRefPattern.MatchString(s) {
		return invalidParams("workspace_ref is not a valid workspace slug (lower case letters, digits, '.', '_' and '-', starting with a letter or digit, at most 100 characters)")
	}
	return nil
}

// checkRepoRef validates project_ref, the repository name within the workspace.
func checkRepoRef(s string) error {
	if !repoRefPattern.MatchString(s) || s == "." || s == ".." {
		return invalidParams("project_ref is not a valid project (repository) name: pass the repo name only, without the workspace")
	}
	return nil
}

func checkRuntimeID(s string) error {
	if !runtimeIDPattern.MatchString(s) {
		return invalidParams("runtime_id is not a runtime id (a lower-case UUID as list_runtimes returns it)")
	}
	return nil
}

func validUUID(s string) bool { return runtimeIDPattern.MatchString(s) }

// runtimePath is /runtimes/{id}[/suffix…] for an already validated id.
func runtimePath(runtimeID string, suffix ...string) (string, error) {
	p, err := proxy.Path(append([]string{"runtimes", runtimeID}, suffix...)...)
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams("runtime_id contains characters that are not allowed in an identifier")
	}
	return p, err
}

// workspaceRuntimesPath is /foundry/workspaces/{ref}/runtimes[/{id}] for an
// already validated workspace ref (and id).
func workspaceRuntimesPath(workspaceRef string, suffix ...string) (string, error) {
	p, err := proxy.Path(append([]string{"foundry", "workspaces", workspaceRef, "runtimes"}, suffix...)...)
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams("workspace_ref or runtime_id contains characters that are not allowed in an identifier")
	}
	return p, err
}

// toolFailure is an upstream or local refusal surfaced as an isError result
// carrying only the text block (typed tools never send structuredContent
// that does not match their output schema).
type toolFailure struct{ text string }

func (f toolFailure) Error() string { return f.text }

// maxFailureDetailBytes caps the upstream error detail a tool failure
// carries. The HEAD is kept (the beginning of an error explains it); the
// cut is marked. failureEnvelopeBytes is the room the {"error":…,
// "status_code":…,"detail":…} wrapper and a non-string detail get on top.
const (
	maxFailureDetailBytes = 4 << 10
	failureEnvelopeBytes  = 512
)

// failureFrom turns an upstream >= 400 response into the same text block
// catalyst-mcp's tools return. Compute error details can carry exception
// text, so the detail is cleaned like any other untrusted text (control and
// format characters removed, secrets scrubbed, ScrubText) and capped at
// maxFailureDetailBytes; a detail that is not a string is cleaned and capped
// as part of the whole text.
func failureFrom(resp proxy.Response) error {
	resp.Body = cleanStringDetail(resp.Body)
	res := proxy.ToolResult(resp)
	if tc, ok := res.Content[0].(*mcp.TextContent); ok {
		return toolFailure{text: cleanHead(tc.Text, maxFailureDetailBytes+failureEnvelopeBytes)}
	}
	return toolFailure{text: fmt.Sprintf("upstream status %d", resp.Status)}
}

// cleanStringDetail returns body with a string "detail" cleaned and capped
// (decoded first, so JSON-escaped control characters are really removed).
// Any other body is returned unchanged.
func cleanStringDetail(body []byte) []byte {
	var obj map[string]json.RawMessage
	if json.Unmarshal(body, &obj) != nil || obj == nil {
		return body
	}
	var detail string
	if raw, ok := obj["detail"]; !ok || json.Unmarshal(raw, &detail) != nil {
		return body
	}
	obj["detail"] = marshalNoHTMLEscape(cleanHead(detail, maxFailureDetailBytes))
	return marshalNoHTMLEscape(obj)
}

func marshalNoHTMLEscape(v any) []byte {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(v) // strings and RawMessage always encode
	return bytes.TrimSpace(buf.Bytes())
}

// runtimeNotFoundDetail is compute's own 404 for a Runtime the caller cannot
// see (api/routes/workspaces.py, R-access). A Runtime outside the requested
// workspace is reported with exactly this, so existence is not revealed.
const runtimeNotFoundDetail = "Workspace not found"

func runtimeNotFound() error {
	res := proxy.LocalErrorResult(http.StatusNotFound, runtimeNotFoundDetail)
	return toolFailure{text: res.Content[0].(*mcp.TextContent).Text}
}

func unexpected(route string) error {
	return toolFailure{text: "unexpected " + route + " response from the compute service"}
}

// getJSON performs one GET with the caller's credential. Proxy failures come
// back as JSON-RPC errors, statuses >= 400 as toolFailure.
func getJSON(ctx context.Context, req *mcp.CallToolRequest, d Deps, path, route string) ([]byte, error) {
	resp, err := d.Proxy.CallRaw(ctx, req, proxyGet(path, route))
	if err != nil {
		return nil, err
	}
	if resp.Status >= 400 {
		return nil, failureFrom(resp)
	}
	return resp.Body, nil
}

// decodeObject decodes a JSON object body; anything else is unexpected.
func decodeObject(body []byte, route string) (map[string]any, error) {
	var obj map[string]any
	if err := json.Unmarshal(body, &obj); err != nil || obj == nil {
		return nil, unexpected(route)
	}
	return obj, nil
}

// upstreamDetail is the string detail of an error body, cleaned, or "".
func upstreamDetail(body []byte) string {
	var e struct {
		Detail any `json:"detail"`
	}
	if json.Unmarshal(body, &e) == nil {
		if s, ok := e.Detail.(string); ok {
			return cleanLine(s, maxStatusMessageRunes)
		}
	}
	return ""
}

func proxyGet(path, route string) proxy.Request {
	return proxy.Request{Method: http.MethodGet, Path: path, Route: route}
}
