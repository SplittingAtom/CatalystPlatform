package proxy

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

func wireOf(t *testing.T, err error) *jsonrpc.Error {
	t.Helper()
	var we *jsonrpc.Error
	if !errors.As(err, &we) {
		t.Fatalf("%v is not a JSON-RPC error", err)
	}
	return we
}

// Mutation slot overflow uses the query-slot code (-32013) and shape.
func TestTooManyMutations(t *testing.T) {
	we := wireOf(t, TooManyMutations())
	if we.Code != CodeTooManyQueries || !strings.Contains(we.Message, "mutation") {
		t.Fatalf("got %d %q", we.Code, we.Message)
	}
	if string(we.Data) != `{"error":"too_many_concurrent_mutations"}` {
		t.Fatalf("data = %s", we.Data)
	}
}

func TestRateLimited(t *testing.T) {
	we := wireOf(t, RateLimited(1500*time.Millisecond))
	if we.Code != CodeRateLimited || CodeRateLimited != -32014 {
		t.Fatalf("code = %d", we.Code)
	}
	var data struct {
		Error      string `json:"error"`
		RetryAfter int    `json:"retry_after_seconds"`
	}
	if err := json.Unmarshal(we.Data, &data); err != nil || data.Error != "rate_limited" || data.RetryAfter != 2 {
		t.Fatalf("data = %s (%v)", we.Data, err)
	}
	if !strings.Contains(we.Message, "rate_limited") || !strings.Contains(we.Message, "2s") {
		t.Fatalf("message = %q", we.Message)
	}
}
