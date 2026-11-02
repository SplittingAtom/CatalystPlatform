// Package app embeds the Lakehouse Explorer MCP App template (spec M11, M19).
// dist/lakehouse-explorer.html is the single-file build of mcp/app (CAT-231);
// its SHA-256 is computed from the embedded bytes, so the hash surfaced in
// resources/read can never drift from what is served.
package app

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
)

// URI is the Explorer's template resource.
const URI = "ui://catalyst/lakehouse-explorer"

// MIMEType is the MCP Apps HTML profile.
const MIMEType = "text/html;profile=mcp-app"

//go:embed dist/lakehouse-explorer.html
var html string

var contentHash = func() string {
	sum := sha256.Sum256([]byte(html))
	return hex.EncodeToString(sum[:])
}()

// HTML returns the embedded template.
func HTML() string { return html }

// ContentHash is the template's SHA-256 (hex).
func ContentHash() string { return contentHash }
