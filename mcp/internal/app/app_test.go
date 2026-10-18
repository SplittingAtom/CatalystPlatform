package app

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"
)

func TestEmbeddedTemplateAndHash(t *testing.T) {
	html := HTML()
	if !strings.HasPrefix(strings.ToLower(strings.TrimSpace(html)), "<!doctype html>") {
		t.Fatalf("embedded template is not an HTML document: %.60q", html)
	}
	sum := sha256.Sum256([]byte(html))
	if ContentHash() != hex.EncodeToString(sum[:]) {
		t.Fatalf("ContentHash %s != sha256 of HTML()", ContentHash())
	}
	if URI != "ui://catalyst/lakehouse-explorer" || MIMEType != "text/html;profile=mcp-app" {
		t.Fatalf("URI/MIME = %s %s", URI, MIMEType)
	}
}
