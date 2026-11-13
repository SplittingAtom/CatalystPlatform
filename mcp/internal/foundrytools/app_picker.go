package foundrytools

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// The Foundry Application Picker MCP App (CAT-250): every application the
// caller can see, across all their workspaces, as logo + name; clicking one
// opens it in a new tab. It is the MCP form of the portal's /apps launcher.
//
// open_application_picker is the launch tool and carries no icons, so a
// model that calls it gets a small answer. get_app_icons (app-only) is the
// one call the app makes afterwards for the logos. Both list through
// compute's membership-scoped workspace route, as list_runtimes does; the
// portal BFF's /apps route is not used (it accepts session JWTs only).

const (
	// pickerMaxWorkspaces caps the workspaces one call lists.
	pickerMaxWorkspaces = 50
	// pickerListParallel is how many workspace listings run at once.
	pickerListParallel = 6
	// iconFetchParallel is how many app favicons are fetched at once.
	iconFetchParallel = 6
	// iconsMaxTotalBytes caps get_app_icons' inlined icons in all.
	iconsMaxTotalBytes = 2 << 20
	// iconsMaxApps caps how many ready apps one get_app_icons call fetches
	// (in list order, so the first screenful gets its logos).
	iconsMaxApps = 100
	// iconsBudget bounds one get_app_icons call's fetching; apps not done by
	// then keep their monogram (and are fetched again next time).
	iconsBudget = 8 * time.Second
)

type openApplicationPickerArgs struct{}

type getAppIconsArgs struct{}

// PickerApp is one application row of the picker.
type PickerApp struct {
	RuntimeID     string `json:"runtime_id"`
	Name          string `json:"name" jsonschema:"the application's display name"`
	WorkspaceRef  string `json:"workspace_ref"`
	ProjectRef    string `json:"project_ref,omitempty" jsonschema:"<workspace>/<repo>"`
	Status        string `json:"status"`
	StatusMessage string `json:"status_message,omitempty"`
	URL           string `json:"url,omitempty" jsonschema:"https://<subdomain>.<apps domain>; open it in a browser when status is ready"`
	AccessTier    string `json:"access_tier,omitempty"`
}

// WorkspaceListError is a workspace whose applications could not be listed.
type WorkspaceListError struct {
	WorkspaceRef string `json:"workspace_ref"`
	Error        string `json:"error"`
}

// OpenApplicationPickerOutput is open_application_picker's structuredContent.
type OpenApplicationPickerOutput struct {
	Apps      []PickerApp          `json:"apps" jsonschema:"ready applications first, then by name"`
	Count     int                  `json:"count"`
	Truncated bool                 `json:"truncated,omitempty" jsonschema:"more workspaces or applications existed than were listed"`
	Errors    []WorkspaceListError `json:"errors,omitempty" jsonschema:"workspaces that could not be listed; the rest still are"`
	Identity  string               `json:"identity,omitempty" jsonschema:"how compute sees the caller: super_admin, member or none"`
	Reason    string               `json:"reason,omitempty" jsonschema:"why there are no workspaces, when compute says"`
}

// AppIcon is one application's favicon.
type AppIcon struct {
	RuntimeID string `json:"runtime_id"`
	Icon      string `json:"icon" jsonschema:"a data: URI (image/*;base64)"`
}

// GetAppIconsOutput is get_app_icons' structuredContent.
type GetAppIconsOutput struct {
	Icons     []AppIcon `json:"icons" jsonschema:"only applications that have an icon; the rest show a monogram"`
	Count     int       `json:"count"`
	Truncated bool      `json:"truncated,omitempty" jsonschema:"some icons were left out to keep the answer small"`
}

// applicationPickerMeta points the launch tool at the template, visible to
// models and Apps hosts alike ("show me my apps").
func applicationPickerMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.ApplicationPickerURI, "visibility": []string{"model", "app"}}}
}

// appIconsMeta keeps get_app_icons app-only: no model is offered a tool
// whose whole answer is base64 images.
func appIconsMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"visibility": []string{"app"}}}
}

func registerApplicationPicker(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "open_application_picker", description: descOpenApplicationPicker,
		annotations: readOnly(), meta: applicationPickerMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ openApplicationPickerArgs) (*mcp.CallToolResult, OpenApplicationPickerOutput, error) {
			out, _, err := pickerApplications(ctx, req, d)
			if err != nil {
				return nil, OpenApplicationPickerOutput{}, err
			}
			return textResult(applicationPickerSummary(out), out), out, nil
		})
	addTyped(r, toolSpec{name: "get_app_icons", description: descGetAppIcons, annotations: readOnly(), meta: appIconsMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ getAppIconsArgs) (*mcp.CallToolResult, GetAppIconsOutput, error) {
			_, runtimes, err := pickerApplications(ctx, req, d)
			if err != nil {
				return nil, GetAppIconsOutput{}, err
			}
			budget, cancel := context.WithTimeout(ctx, iconsBudget)
			out := appIcons(budget, d.Icons, runtimes)
			cancel()
			if err := ctx.Err(); err != nil {
				return nil, GetAppIconsOutput{}, err
			}
			// The model never sees this tool; the text block stays a count.
			return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{
				Text: fmt.Sprintf("%d application icon(s).", out.Count)}}}, out, nil
		})
}

// pickerApplications lists the caller's workspaces, then each one's
// application Runtimes (pickerListParallel at a time). A workspace that fails
// to list is reported in Errors; only a cancelled call fails the tool. It
// also returns the Runtimes themselves (their slugs locate each app's
// in-cluster Service) for get_app_icons.
func pickerApplications(ctx context.Context, req *mcp.CallToolRequest, d Deps) (OpenApplicationPickerOutput, []Runtime, error) {
	ws, err := listWorkspaces(ctx, req, d)
	if err != nil {
		return OpenApplicationPickerOutput{}, nil, err
	}
	out := OpenApplicationPickerOutput{Apps: []PickerApp{}, Identity: ws.Identity, Reason: ws.Reason, Truncated: ws.Truncated}
	refs := make([]string, 0, len(ws.Workspaces))
	for _, w := range ws.Workspaces {
		refs = append(refs, w.Ref)
	}
	if len(refs) > pickerMaxWorkspaces {
		refs, out.Truncated = refs[:pickerMaxWorkspaces], true
	}

	lists := make([]ListRuntimesOutput, len(refs))
	errs := make([]error, len(refs))
	sem := make(chan struct{}, pickerListParallel)
	var wg sync.WaitGroup
	for i, ref := range refs {
		wg.Add(1)
		go func() {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			lists[i], errs[i] = listRuntimes(ctx, req, d, listRuntimesArgs{WorkspaceRef: ref, Type: "application"})
		}()
	}
	wg.Wait()
	if err := ctx.Err(); err != nil {
		return OpenApplicationPickerOutput{}, nil, err
	}

	var runtimes []Runtime
	for i, ref := range refs {
		if errs[i] != nil {
			out.Errors = append(out.Errors, WorkspaceListError{WorkspaceRef: ref,
				Error: cleanLine(errs[i].Error(), maxStatusMessageRunes)})
			continue
		}
		out.Truncated = out.Truncated || lists[i].Truncated
		runtimes = append(runtimes, lists[i].Runtimes...)
	}
	// Sort before truncating, so a cut drops stopped apps before ready ones.
	sort.SliceStable(runtimes, func(a, b int) bool {
		ra, rb := runtimes[a].Status == "ready", runtimes[b].Status == "ready"
		if ra != rb {
			return ra
		}
		return strings.ToLower(appDisplayName(runtimes[a])) < strings.ToLower(appDisplayName(runtimes[b]))
	})
	if len(runtimes) > maxListedRuntimes {
		runtimes, out.Truncated = runtimes[:maxListedRuntimes], true
	}
	for _, rt := range runtimes {
		out.Apps = append(out.Apps, PickerApp{RuntimeID: rt.ID, Name: appDisplayName(rt), WorkspaceRef: rt.WorkspaceRef,
			ProjectRef: rt.ProjectRef, Status: rt.Status, StatusMessage: rt.StatusMessage, URL: rt.URL, AccessTier: rt.AccessTier})
	}
	out.Count = len(out.Apps)
	return out, runtimes, nil
}

// appDisplayName is the name the portal launcher shows: Runtime names are
// "<workspace>-<project>--<label>", and the label (dashes as spaces) is the
// app's name.
func appDisplayName(rt Runtime) string {
	name := rt.Name
	if _, label, ok := strings.Cut(name, "--"); ok {
		name = label
	}
	if name = strings.TrimSpace(strings.ReplaceAll(name, "-", " ")); name != "" {
		return name
	}
	if rt.Subdomain != "" {
		return rt.Subdomain
	}
	return "app"
}

// appIcons fetches the first iconsMaxApps ready applications' favicons
// (iconFetchParallel at a time, within ctx's budget) and keeps those that fit
// iconsMaxTotalBytes, in list order.
func appIcons(ctx context.Context, f *IconFetcher, runtimes []Runtime) GetAppIconsOutput {
	out := GetAppIconsOutput{Icons: []AppIcon{}}
	if f == nil {
		return out
	}
	icons := make([]string, len(runtimes))
	sem := make(chan struct{}, iconFetchParallel)
	var wg sync.WaitGroup
	fetched := 0
	for i, rt := range runtimes {
		if rt.Status != "ready" {
			continue
		}
		if fetched == iconsMaxApps {
			out.Truncated = true
			break
		}
		fetched++
		wg.Add(1)
		go func() {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
			case <-ctx.Done():
				return // the budget ran out before this app's turn
			}
			defer func() { <-sem }()
			icons[i] = f.Icon(ctx, rt)
		}()
	}
	wg.Wait()
	total := 0
	for i, icon := range icons {
		if icon == "" {
			continue
		}
		if total+len(icon) > iconsMaxTotalBytes {
			out.Truncated = true
			continue
		}
		total += len(icon)
		out.Icons = append(out.Icons, AppIcon{RuntimeID: runtimes[i].ID, Icon: icon})
	}
	out.Count = len(out.Icons)
	return out
}

// applicationPickerSummary counts; app names stay out of it (other users' text).
func applicationPickerSummary(out OpenApplicationPickerOutput) string {
	if out.Count == 0 && len(out.Errors) == 0 {
		if out.Reason != "" {
			return "No applications: " + cleanLine(out.Reason, maxStatusMessageRunes)
		}
		return "No applications are deployed in your workspaces."
	}
	ready := 0
	for _, a := range out.Apps {
		if a.Status == "ready" {
			ready++
		}
	}
	s := fmt.Sprintf("%d application(s), %d ready. Click one in the Application Picker to open it in a new tab.", out.Count, ready)
	if len(out.Errors) > 0 {
		s += fmt.Sprintf(" %d workspace(s) could not be listed.", len(out.Errors))
	}
	return s
}
