package proxy

import (
	"bytes"
	"encoding/json"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// rawFallbackChars matches the Python server's response.text[:2000].
const rawFallbackChars = 2000

const indentUnit = "  "

// maxIndentedTextBytes bounds the text block. Indentation grows with nesting
// depth, so a deeply nested body above this budget is emitted compact instead
// of indented (security review, CAT-219).
const maxIndentedTextBytes = 32 << 20

// ToolResult converts an upstream response into the tool result every
// untyped tool returns (spec M7, M8):
//
//   - 2xx: structuredContent is the REST body verbatim (non-objects
//     wrapped as {"result": …}, non-JSON as {"raw": …}); the text block is the
//     same JSON indented by two spaces, as the Python server emitted it.
//   - >= 400: isError, structuredContent {status_code, detail}; the text
//     block keeps the Python shape {"error": true, "status_code", "detail"}
//     byte for byte (owner decision 2026-10-18).
func ToolResult(resp Response) *mcp.CallToolResult {
	body := normalizeBody(resp.Body)
	if resp.Status >= 400 {
		return errorResult(resp.Status, detailOf(body))
	}
	if !isObject(body) {
		body = wrap("result", body)
	}
	return &mcp.CallToolResult{
		Content:           []mcp.Content{&mcp.TextContent{Text: indent(body)}},
		StructuredContent: json.RawMessage(body),
	}
}

func errorResult(status int, detail json.RawMessage) *mcp.CallToolResult {
	code := strconv.Itoa(status)
	text := `{"error":true,"status_code":` + code + `,"detail":` + string(detail) + `}`
	structured := `{"status_code":` + code + `,"detail":` + string(detail) + `}`
	return &mcp.CallToolResult{
		IsError:           true,
		Content:           []mcp.Content{&mcp.TextContent{Text: indent([]byte(text))}},
		StructuredContent: json.RawMessage(structured),
	}
}

// normalizeBody returns the body if it is one JSON value, else {"raw": text}.
func normalizeBody(body []byte) json.RawMessage {
	trimmed := bytes.TrimSpace(body)
	if len(trimmed) > 0 && utf8.Valid(trimmed) && json.Valid(trimmed) {
		return json.RawMessage(trimmed)
	}
	text := strings.ToValidUTF8(string(body), "�")
	if utf8.RuneCountInString(text) > rawFallbackChars {
		text = string([]rune(text)[:rawFallbackChars])
	}
	encoded, _ := json.Marshal(text) // a Go string always encodes
	return wrap("raw", encoded)
}

// detailOf mirrors Python's body.get("detail", body) for dict bodies.
func detailOf(body json.RawMessage) json.RawMessage {
	if !isObject(body) {
		return body
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(body, &fields); err != nil {
		return body
	}
	if detail, ok := fields["detail"]; ok {
		return detail
	}
	return body
}

func isObject(v json.RawMessage) bool { return len(v) > 0 && v[0] == '{' }

func wrap(key string, value json.RawMessage) json.RawMessage {
	return json.RawMessage(`{"` + key + `":` + string(value) + `}`)
}

// indent re-indents valid JSON without re-encoding it, so key order, number
// forms and string escapes stay exactly as the API produced them. Output that
// would exceed maxIndentedTextBytes is returned compact.
func indent(v []byte) string {
	if indentedSize(v) > maxIndentedTextBytes {
		var compact bytes.Buffer
		if err := json.Compact(&compact, v); err != nil {
			return string(v)
		}
		return compact.String()
	}
	var out bytes.Buffer
	if err := json.Indent(&out, v, "", indentUnit); err != nil {
		return string(v)
	}
	return out.String()
}

// indentedSize is an allocation-free upper bound on len(indent(v)): every
// structural character outside strings may start a new line indented by its
// depth, and every colon gains a space.
func indentedSize(v []byte) int {
	size, depth, inString, escaped := 0, 0, false, false
	for _, c := range v {
		size++
		if inString {
			switch {
			case escaped:
				escaped = false
			case c == '\\':
				escaped = true
			case c == '"':
				inString = false
			}
			continue
		}
		switch c {
		case '"':
			inString = true
		case '{', '[':
			depth++
			size += 1 + len(indentUnit)*depth
		case '}', ']':
			depth--
			size += 1 + len(indentUnit)*max(depth, 0)
		case ',':
			size += 1 + len(indentUnit)*depth
		case ':':
			size++
		}
	}
	return size
}

// LocalErrorResult is an isError tool result for a refusal decided in this
// server (e.g. the read-only SQL classifier), shaped exactly like an API
// error so callers cannot tell the layers apart (Python returned
// {"error": true, "status_code": 400, "detail": str(exc)}).
func LocalErrorResult(status int, detail string) *mcp.CallToolResult {
	encoded, _ := json.Marshal(detail) // a Go string always encodes
	return errorResult(status, encoded)
}
