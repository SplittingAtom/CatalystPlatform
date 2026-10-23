package foundrytools

import (
	"context"
	"fmt"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// descGetQuota is the description of get_quota. It lives next to the tool
// (not in descriptions.go) and is frozen in testdata/foundry-tools-list.json
// once the fixture is regenerated.

// quotaTypes are the Runtime types the quota covers, in display order.
var quotaTypes = []string{"development", "application", "agent", "model"}

type getQuotaArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case; quota is per caller, not per workspace"`
}

// QuotaCounts holds one number per Runtime type; null means unknown (or,
// for remaining, unlimited).
type QuotaCounts struct {
	Development *int64 `json:"development"`
	Application *int64 `json:"application"`
	Agent       *int64 `json:"agent"`
	Model       *int64 `json:"model"`
}

// PauseSettings is the platform's workload pause policy.
type PauseSettings struct {
	Enabled    bool   `json:"enabled"`
	MaxMinutes *int64 `json:"max_minutes" jsonschema:"longest a paused workload is kept, minutes"`
}

// GetQuotaOutput is get_quota's structuredContent.
type GetQuotaOutput struct {
	WorkspaceRef string        `json:"workspace_ref"`
	Unlimited    bool          `json:"unlimited" jsonschema:"true for an admin: no cap applies"`
	Limits       QuotaCounts   `json:"limits" jsonschema:"per-type cap on running Runtimes; 0 means unlimited"`
	Running      QuotaCounts   `json:"running" jsonschema:"Runtimes you currently have running, per type"`
	Remaining    QuotaCounts   `json:"remaining" jsonschema:"limit minus running, never below 0; null when the type is unlimited"`
	Pause        PauseSettings `json:"pause"`
}

func registerQuota(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_quota", description: descGetQuota, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getQuotaArgs) (*mcp.CallToolResult, GetQuotaOutput, error) {
			out, err := getQuota(ctx, req, d, in)
			if err != nil {
				return nil, GetQuotaOutput{}, err
			}
			return textResult(quotaSummary(out), out), out, nil
		})
}

// getQuota is GET /runtimes/quota (contract §5): authenticated only, per
// caller. workspace_ref is validated and echoed, never sent.
func getQuota(ctx context.Context, req *mcp.CallToolRequest, d Deps, in getQuotaArgs) (GetQuotaOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return GetQuotaOutput{}, err
	}
	body, err := getJSON(ctx, req, d, "/runtimes/quota", "/runtimes/quota")
	if err != nil {
		return GetQuotaOutput{}, err
	}
	obj, err := decodeObject(body, "/runtimes/quota")
	if err != nil {
		return GetQuotaOutput{}, err
	}
	m := Allow(obj, []string{"unlimited", "limits", "running", "pause"})
	out := GetQuotaOutput{WorkspaceRef: in.WorkspaceRef}
	if b := boolean(m, "unlimited"); b != nil {
		out.Unlimited = *b
	}
	limits, _ := m["limits"].(map[string]any)
	running, _ := m["running"].(map[string]any)
	out.Limits, out.Running = countsOf(limits), countsOf(running)
	out.Remaining = remainingOf(out.Unlimited, out.Limits, out.Running)
	if p, ok := m["pause"].(map[string]any); ok {
		if b := boolean(p, "enabled"); b != nil {
			out.Pause.Enabled = *b
		}
		out.Pause.MaxMinutes = nonNegative(p, "max_minutes")
	}
	return out, nil
}

// nonNegative is integer() that also refuses negative values.
func nonNegative(m map[string]any, key string) *int64 {
	if n := integer(m, key); n != nil && *n >= 0 {
		return n
	}
	return nil
}

func countsOf(m map[string]any) QuotaCounts {
	return QuotaCounts{Development: nonNegative(m, "development"), Application: nonNegative(m, "application"),
		Agent: nonNegative(m, "agent"), Model: nonNegative(m, "model")}
}

func (c QuotaCounts) get(typ string) *int64 {
	switch typ {
	case "development":
		return c.Development
	case "application":
		return c.Application
	case "agent":
		return c.Agent
	}
	return c.Model
}

// remainingOf computes limit - running per type. It is null when the whole
// quota is unlimited, when the type's limit is 0 (unlimited) or unknown, and
// never negative (a lowered cap can leave running above it).
func remainingOf(unlimited bool, limits, running QuotaCounts) QuotaCounts {
	var out QuotaCounts
	if unlimited {
		return out
	}
	rem := func(typ string) *int64 {
		l := limits.get(typ)
		if l == nil || *l == 0 {
			return nil
		}
		var used int64
		if r := running.get(typ); r != nil {
			used = *r
		}
		left := max(*l-used, 0)
		return &left
	}
	return QuotaCounts{Development: rem("development"), Application: rem("application"),
		Agent: rem("agent"), Model: rem("model")}
}

// quotaSummary holds numbers only (for example "application 3/5 running").
func quotaSummary(out GetQuotaOutput) string {
	parts := make([]string, 0, len(quotaTypes))
	for _, typ := range quotaTypes {
		run := "?"
		if r := out.Running.get(typ); r != nil {
			run = fmt.Sprint(*r)
		}
		l := out.Limits.get(typ)
		if out.Unlimited || (l != nil && *l == 0) {
			parts = append(parts, fmt.Sprintf("%s %s running (no limit)", typ, run))
		} else if l != nil {
			parts = append(parts, fmt.Sprintf("%s %s/%d running", typ, run, *l))
		} else {
			parts = append(parts, fmt.Sprintf("%s %s running", typ, run))
		}
	}
	return fmt.Sprintf("Quota: %s.", strings.Join(parts, ", "))
}
