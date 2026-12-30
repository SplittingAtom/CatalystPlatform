package tools

import (
	"net/http"
	"testing"
)

func TestListEventTypesReadsTheCatalog(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	for _, tc := range []struct {
		args  map[string]any
		query string
	}{
		{map[string]any{}, ""},
		{map[string]any{"stream": nil, "event_type": ""}, ""},
		{map[string]any{"stream": "events:compute"}, "stream=events%3Acompute"},
		{map[string]any{"event_type": "table.created"}, "event_type=table.created"},
	} {
		api.respond(http.StatusOK, `{"event_types":[],"total":0}`)
		res, err := call(t, cs, "list_event_types", tc.args)
		if err != nil || res.IsError {
			t.Fatalf("%v: %v %+v", tc.args, err, res)
		}
		got := api.last(t)
		if got.Method != "GET" || got.Path != "/event-hub/catalog" || got.Query != tc.query || got.APIKey != testKey {
			t.Errorf("%v: upstream = %+v", tc.args, got)
		}
	}
	api.respond(http.StatusNotFound, `{"detail":"Event type not in the catalog"}`)
	if res, err := call(t, cs, "list_event_types", map[string]any{"event_type": "nope"}); err != nil || !res.IsError {
		t.Errorf("unknown type: %v %+v", err, res)
	}
}
