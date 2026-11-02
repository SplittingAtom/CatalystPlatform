package foundrytools

import (
	"context"
	"errors"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

func rpcCode(err error) int64 {
	var we *jsonrpc.Error
	if errors.As(err, &we) {
		return we.Code
	}
	return 0
}

type fakeClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *fakeClock) Now() time.Time { c.mu.Lock(); defer c.mu.Unlock(); return c.now }

// The 3rd concurrent mutation of one principal fails with the slot error
// catalyst-mcp uses (-32013) while two are in flight; reads are unaffected.
func TestThirdConcurrentMutationGetsTheSlotError(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
	f.replyJSON(t, "/runtimes/"+idA+"/health", healthFixture())
	entered := make(chan struct{}, 4)
	unblock := make(chan struct{})
	f.handle("/runtimes/"+idA+"/start", func(w http.ResponseWriter, _ *http.Request) {
		entered <- struct{}{}
		<-unblock
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"id":"` + idA + `","type":"development","status":"starting","project_ref":"acme/site"}`))
	})
	d := mutationDeps()
	d.MutationSlots = limits.NewQuerySlots(2, 100*time.Millisecond)
	cs := sessionWith(t, f, d)
	args := map[string]any{"workspace_ref": "acme", "runtime_id": idA}
	var wg sync.WaitGroup
	errs := make([]error, 2)
	for i := range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			res, err := cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "start_runtime", Arguments: args})
			if err == nil && res.IsError {
				err = errors.New(resultText(res))
			}
			errs[i] = err
		}()
	}
	<-entered
	<-entered
	_, err := call(t, cs, "start_runtime", args)
	if rpcCode(err) != proxy.CodeTooManyQueries {
		t.Fatalf("3rd concurrent mutation err = %v, want code %d", err, proxy.CodeTooManyQueries)
	}
	if res, err := call(t, cs, "get_runtime", args); err != nil || res.IsError {
		t.Fatalf("a read was held back by full mutation slots: %v %s", err, resultText(res))
	}
	close(unblock)
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			t.Fatalf("an in-flight mutation failed: %v", err)
		}
	}
	if n := len(postsOf(f)); n != 2 {
		t.Fatalf("%d POSTs, want 2 (the refused one never went upstream)", n)
	}
}

// The 11th mutation in a minute is refused with the rate-limit error before
// any upstream mutation; reads are unaffected.
func TestEleventhMutationInAMinuteIsRateLimited(t *testing.T) {
	f := newFakeCompute(t)
	ownRuntime(t, f, "start", "starting")
	f.replyJSON(t, "/runtimes/"+idA+"/health", healthFixture())
	clk := &fakeClock{now: time.Unix(1_700_000_000, 0)}
	d := mutationDeps()
	d.MutationRate = limits.NewWindowLimiter(10, time.Minute, 100, clk.Now)
	cs := sessionWith(t, f, d)
	args := map[string]any{"workspace_ref": "acme", "runtime_id": idA}
	for i := range 10 {
		if res, err := call(t, cs, "start_runtime", args); err != nil || res.IsError {
			t.Fatalf("mutation %d: %v %s", i+1, err, resultText(res))
		}
	}
	_, err := call(t, cs, "start_runtime", args)
	if rpcCode(err) != proxy.CodeRateLimited {
		t.Fatalf("11th mutation err = %v, want code %d", err, proxy.CodeRateLimited)
	}
	if n := len(postsOf(f)); n != 10 {
		t.Fatalf("%d POSTs, want 10", n)
	}
	for range 3 {
		if res, err := call(t, cs, "get_runtime", args); err != nil || res.IsError {
			t.Fatalf("a read was rate limited: %v %s", err, resultText(res))
		}
	}
	// A refusal made locally (confirm_self) does not spend the budget either.
	clk.mu.Lock()
	clk.now = clk.now.Add(time.Minute)
	clk.mu.Unlock()
	for range 3 {
		res, _ := call(t, cs, "stop_runtime", args)
		if res == nil || !res.IsError {
			t.Fatal("own stop without confirm_self was not refused")
		}
	}
	for i := range 10 {
		if res, err := call(t, cs, "start_runtime", args); err != nil || res.IsError {
			t.Fatalf("mutation %d after the window: %v", i+1, err)
		}
	}
}
