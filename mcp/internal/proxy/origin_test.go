package proxy

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestCallForwardsWhatTheClientSaysAboutADeploy(t *testing.T) {
	var got http.Header
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Clone()
		_, _ = io.WriteString(w, `{}`)
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	in := toolRequest(http.Header{
		"Authorization":          {"Bearer " + secretKey},
		"X-Foundry-Client":       {"Kaiju"},
		"X-Foundry-Agent":        {"builder"},
		"X-Foundry-Conversation": {"conv-1"},
		"X-Internal-Token":       {"must-not-pass"},
		"X-Forwarded-User":       {"someone-else"},
	})
	deploy := Request{Method: http.MethodPost, Path: mustPath(t, "runtimes", "a", "deploy")}

	for name, call := range map[string]func(Request) error{
		"Call":    func(r Request) error { _, err := c.Call(context.Background(), in, r); return err },
		"CallRaw": func(r Request) error { _, err := c.CallRaw(context.Background(), in, r); return err },
	} {
		if err := call(deploy); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if got.Get("X-Foundry-Client") != "Kaiju" || got.Get("X-Foundry-Agent") != "builder" ||
			got.Get("X-Foundry-Conversation") != "conv-1" {
			t.Fatalf("%s: origin not forwarded: %v", name, got)
		}
		if got.Get("X-Internal-Token") != "" || got.Get("X-Forwarded-User") != "" {
			t.Fatalf("%s: forwarded a header it must not", name)
		}
		if got.Get("X-API-Key") != secretKey {
			t.Fatalf("%s: credential missing", name)
		}
		if err := call(Request{Method: http.MethodGet, Path: mustPath(t, "runtimes")}); err != nil {
			t.Fatalf("%s read: %v", name, err)
		}
		if got.Get("X-Foundry-Conversation") != "" {
			t.Fatalf("%s: a read carried the conversation", name)
		}
	}
}
