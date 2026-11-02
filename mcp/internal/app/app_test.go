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

// CAT-241 / CAT-242: three templates, each an HTML document hashed from its own bytes.
func TestEveryTemplateIsServedAndHashed(t *testing.T) {
	want := []string{URI, PickerURI, QueryURI}
	got := Templates()
	if len(got) != len(want) {
		t.Fatalf("templates = %d, want %d", len(got), len(want))
	}
	for i, tpl := range got {
		if tpl.URI != want[i] {
			t.Errorf("template %d uri = %s, want %s", i, tpl.URI, want[i])
		}
		if !strings.HasPrefix(strings.ToLower(strings.TrimSpace(tpl.HTML())), "<!doctype html>") {
			t.Errorf("%s is not an HTML document: %.60q", tpl.URI, tpl.HTML())
		}
		sum := sha256.Sum256([]byte(tpl.HTML()))
		if tpl.ContentHash() != hex.EncodeToString(sum[:]) {
			t.Errorf("%s hash mismatch", tpl.URI)
		}
		if found, ok := Lookup(tpl.URI); !ok || found.URI != tpl.URI {
			t.Errorf("Lookup(%s) = %v %v", tpl.URI, found.URI, ok)
		}
	}
	if _, ok := Lookup("ui://catalyst/other"); ok {
		t.Error("Lookup of an unserved uri succeeded")
	}
}

// WS 79b07e43: foundry-mcp's one template, hashed from its own bytes, kept
// out of catalyst-mcp's set and findable by Lookup.
func TestFoundryTemplateIsServedAndHashed(t *testing.T) {
	got := FoundryTemplates()
	if len(got) != 1 || got[0].URI != WorkspacePickerURI || got[0].Name != "workspace-picker" {
		t.Fatalf("foundry templates = %+v", got)
	}
	tpl := got[0]
	if !strings.HasPrefix(strings.ToLower(strings.TrimSpace(tpl.HTML())), "<!doctype html>") {
		t.Errorf("%s is not an HTML document: %.60q", tpl.URI, tpl.HTML())
	}
	sum := sha256.Sum256([]byte(tpl.HTML()))
	if tpl.ContentHash() != hex.EncodeToString(sum[:]) {
		t.Errorf("%s hash mismatch", tpl.URI)
	}
	if found, ok := Lookup(WorkspacePickerURI); !ok || found.ContentHash() != tpl.ContentHash() {
		t.Errorf("Lookup(%s) = %v %v", WorkspacePickerURI, found.URI, ok)
	}
	for _, lake := range Templates() {
		if lake.URI == WorkspacePickerURI {
			t.Error("the Workspace Picker is in catalyst-mcp's template set")
		}
	}
}
