// get_app_url: where an application Runtime is served.
//
// The URL is https://<subdomain>.<apps base domain>, built locally so an
// agent learns it as soon as create_runtime answers. When the Runtime is
// ready the server confirms it with compute's GET /runtimes/{id}/open-url
// (reader access) and prefers that answer, stripped of any userinfo, query
// or fragment. Development Runtimes are refused before anything is sent:
// their open URL carries a session credential (contract: never returned).
package foundrytools

import (
	"context"
	"fmt"
	"net/url"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const routeOpenURL = "/runtimes/{id}/open-url"

type getAppURLArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the application Runtime id (a UUID from list_runtimes or create_runtime)"`
}

// AppURLOutput is get_app_url's structuredContent.
type AppURLOutput struct {
	WorkspaceRef string `json:"workspace_ref"`
	RuntimeID    string `json:"runtime_id"`
	Name         string `json:"name"`
	URL          string `json:"url" jsonschema:"https://<subdomain>.<apps domain>"`
	Status       string `json:"status" jsonschema:"the Runtime's status; the app answers only when ready"`
	Ready        bool   `json:"ready"`
	Verified     bool   `json:"verified" jsonschema:"compute confirmed this URL (the Runtime is ready)"`
	AccessTier   string `json:"access_tier,omitempty"`
	Access       string `json:"access" jsonschema:"who can open the URL"`
}

// accessText explains an access tier to the caller (workspace is the default).
func accessText(tier, workspaceRef string) string {
	switch tier {
	case "private":
		return "only you, the Runtime's owner, after signing in to Catalyst"
	case "authenticated":
		return "anyone with a Catalyst login"
	case "public":
		return "anyone on the internet, no sign-in"
	default:
		return fmt.Sprintf("members of workspace %s, after signing in to Catalyst", workspaceRef)
	}
}

func registerAppURL(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_app_url", description: descGetAppURL, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getAppURLArgs) (*mcp.CallToolResult, AppURLOutput, error) {
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, AppURLOutput{}, err
			}
			out, err := appURL(ctx, req, d, in.WorkspaceRef, rt)
			if err != nil {
				return nil, AppURLOutput{}, err
			}
			return textResult(appURLSummary(out), out), out, nil
		})
}

// appURL builds (and, when ready, confirms) the URL of application Runtime rt.
func appURL(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef string, rt Runtime) (AppURLOutput, error) {
	if rt.Type != "application" {
		return AppURLOutput{}, toolFailure{text: fmt.Sprintf(
			"Runtime %s (%s) is a %s Runtime; only application Runtimes have a public URL. Development Runtimes "+
				"open through the Foundry portal with a session credential that this server never returns.", rt.ID, rt.Name, rt.Type)}
	}
	if d.AppsBaseDomain == "" {
		return AppURLOutput{}, toolFailure{text: "get_app_url is not configured with an apps domain; no URL can be given"}
	}
	if !subdomainPattern.MatchString(rt.Subdomain) {
		return AppURLOutput{}, toolFailure{text: fmt.Sprintf(
			"Runtime %s (%s) has no subdomain yet, so it has no URL; check get_runtime once it is provisioning.", rt.ID, rt.Name)}
	}
	out := AppURLOutput{WorkspaceRef: workspaceRef, RuntimeID: rt.ID, Name: rt.Name,
		URL: "https://" + rt.Subdomain + "." + d.AppsBaseDomain, Status: rt.Status,
		Ready: rt.Status == "ready", AccessTier: rt.AccessTier, Access: accessText(rt.AccessTier, workspaceRef)}
	if !out.Ready {
		return out, nil
	}
	confirmed, err := confirmedOpenURL(ctx, req, d, rt.ID)
	if err != nil {
		return AppURLOutput{}, err
	}
	if confirmed != "" {
		out.URL, out.Verified = confirmed, true
	}
	return out, nil
}

// confirmedOpenURL asks compute for the open URL and returns it reduced to
// scheme and host ("" when compute refuses or answers something else). Only
// a cancelled call is an error: the locally built URL still stands.
func confirmedOpenURL(ctx context.Context, req *mcp.CallToolRequest, d Deps, runtimeID string) (string, error) {
	p, err := runtimePath(runtimeID, "open-url")
	if err != nil {
		return "", err
	}
	resp, err := d.Proxy.CallRaw(ctx, req, proxyGet(p, routeOpenURL))
	if err != nil {
		if ctx.Err() != nil {
			return "", err
		}
		return "", nil
	}
	if resp.Status >= 400 {
		return "", nil
	}
	obj, err := decodeObject(resp.Body, routeOpenURL)
	if err != nil {
		return "", nil
	}
	raw, _ := obj["url"].(string)
	return hostOnlyURL(raw), nil
}

// hostOnlyURL reduces an https URL to https://<host>, dropping userinfo,
// path, query and fragment; anything that is not an https URL is "".
func hostOnlyURL(raw string) string {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.Opaque != "" {
		return ""
	}
	return "https://" + strings.ToLower(u.Host)
}

// withAppURL returns rt with its URL set when it is an application with a
// subdomain and the server knows the apps domain (the Runtime is copied, not
// mutated). list_runtimes and get_runtime carry it so the Workspace Picker
// can open an app without another call.
func withAppURL(rt Runtime, appsDomain string) Runtime {
	if rt.Type == "application" && appsDomain != "" && subdomainPattern.MatchString(rt.Subdomain) {
		rt.URL = "https://" + rt.Subdomain + "." + appsDomain
	}
	return rt
}

func appURLSummary(out AppURLOutput) string {
	if out.Ready {
		return fmt.Sprintf("%s is serving at %s (%s).", out.Name, out.URL, out.Access)
	}
	return fmt.Sprintf("%s will serve at %s once it is ready (status now %s); %s.", out.Name, out.URL, out.Status, out.Access)
}
