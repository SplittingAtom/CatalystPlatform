package foundrytools

import (
	"math"
	"strings"
)

// Caps on untrusted upstream text (contract §1, §13).
const (
	maxListedRuntimes     = 500
	maxPreCrashLogBytes   = 64 << 10
	maxStatusMessageRunes = 300
	maxNameRunes          = 200
	maxDescriptionRunes   = 500
	maxLabelRunes         = 100
	maxTokenRunes         = 32
	maxTimestampRunes     = 40
)

// runtimeFields is the allow-list of upstream Runtime keys, from the list
// serializer (runtimes.py:104-127) and the detail model (models/compute.py
// Workspace). namespace is read for applications only (secret_namespace).
// Everything else (credential ids, URLs, ssh port,
// owner id, app command, smuggled extras) is never read.
var runtimeFields = []string{
	// list and detail
	"id", "slug", "name", "type", "status", "status_message", "project_ref", "workspace_ref",
	"owner_name", "created_at", "paused_at", "cpus", "memory_mb", "storage_gb", "access_tier", "subdomain",
	// list only
	"container", "container_id", "package", "mine",
	// detail only
	"runtime_name", "runtime_id", "runtime_slug", "package_name", "description", "provision_phase",
	"init_progress", "effective_access", "always_on", "idle_timeout_minutes", "updated_at", "ready_at",
	"last_started_at", "last_stopped_at",
	// applications: where a Secret for them goes, and which they read (CAT-327)
	"namespace", "secret_names",
}

// healthFields is the allow-list of GET /runtimes/{id}/health.
var healthFields = []string{"health", "ready", "restart_count", "crash_reason", "exit_code", "pre_crash_logs"}

// InitProgress is a provisioning Runtime's init step counter.
type InitProgress struct {
	Total     *int64 `json:"total,omitempty"`
	Completed *int64 `json:"completed,omitempty"`
	Current   string `json:"current,omitempty"`
}

// Runtime is the allow-listed projection of one compute Runtime. Strings
// are untrusted user or upstream text, cleaned and capped.
type Runtime struct {
	ID            string   `json:"id" jsonschema:"the Runtime id (pass to get_runtime)"`
	Name          string   `json:"name"`
	Slug          string   `json:"slug,omitempty"`
	Type          string   `json:"type" jsonschema:"development, application or model"`
	Status        string   `json:"status"`
	StatusMessage string   `json:"status_message,omitempty"`
	WorkspaceRef  string   `json:"workspace_ref" jsonschema:"the Foundry workspace the Runtime is attributed to"`
	ProjectRef    string   `json:"project_ref,omitempty" jsonschema:"<workspace>/<repo>; absent for Project-less Runtimes"`
	Container     string   `json:"container,omitempty" jsonschema:"the Container (runtime definition) display name"`
	ContainerID   string   `json:"container_id,omitempty"`
	ContainerSlug string   `json:"container_slug,omitempty"`
	Package       string   `json:"package,omitempty"`
	AccessTier    string   `json:"access_tier,omitempty"`
	Subdomain     string   `json:"subdomain,omitempty"`
	URL           string   `json:"url,omitempty" jsonschema:"where an application Runtime is served (https://<subdomain>.<apps domain>); applications only, see get_app_url"`
	OwnerName     string   `json:"owner_name,omitempty"`
	Mine          *bool    `json:"mine,omitempty" jsonschema:"whether the caller owns the Runtime (list_runtimes only)"`
	CPUs          *float64 `json:"cpus,omitempty"`
	MemoryMB      *int64   `json:"memory_mb,omitempty"`
	StorageGB     *int64   `json:"storage_gb,omitempty"`
	CreatedAt     string   `json:"created_at,omitempty"`
	UpdatedAt     string   `json:"updated_at,omitempty"`
	PausedAt      string   `json:"paused_at,omitempty"`
	ReadyAt       string   `json:"ready_at,omitempty"`
	LastStartedAt string   `json:"last_started_at,omitempty"`
	LastStoppedAt string   `json:"last_stopped_at,omitempty"`
	// Applications only (CAT-327).
	SecretNamespace string   `json:"secret_namespace,omitempty" jsonschema:"applications only: the Kubernetes namespace a Secret for this application must be written to"`
	SecretNames     []string `json:"secret_names,omitempty" jsonschema:"applications only: names of the Secrets it reads as environment variables, never their values"`
	// Detail only (get_runtime).
	Description        string        `json:"description,omitempty"`
	ProvisionPhase     string        `json:"provision_phase,omitempty"`
	InitProgress       *InitProgress `json:"init_progress,omitempty"`
	EffectiveAccess    string        `json:"effective_access,omitempty" jsonschema:"the caller's access level to this Runtime"`
	AlwaysOn           *bool         `json:"always_on,omitempty"`
	IdleTimeoutMinutes *int64        `json:"idle_timeout_minutes,omitempty"`
}

// RuntimeHealth is the allow-listed projection of GET /runtimes/{id}/health.
type RuntimeHealth struct {
	Health                string `json:"health" jsonschema:"ok, starting, stopped, crashed or degraded"`
	Ready                 *bool  `json:"ready,omitempty"`
	RestartCount          *int64 `json:"restart_count,omitempty"`
	CrashReason           string `json:"crash_reason,omitempty"`
	ExitCode              *int64 `json:"exit_code,omitempty"`
	PreCrashLogs          string `json:"pre_crash_logs,omitempty" jsonschema:"the previous container's last log lines (untrusted, secrets scrubbed, at most 64 KB)"`
	PreCrashLogsTruncated bool   `json:"pre_crash_logs_truncated,omitempty"`
}

// projectRuntime builds the Runtime projection of one upstream row. ok is
// false when the row has no valid id (it is then never shown).
func projectRuntime(row map[string]any) (Runtime, bool) {
	m := Allow(row, runtimeFields)
	id, _ := m["id"].(string)
	if !validUUID(id) {
		return Runtime{}, false
	}
	projectRef := validProjectRef(m["project_ref"])
	r := Runtime{
		ID: id, Name: text(m, "name", maxNameRunes), Type: token(m, "type"), Status: token(m, "status"),
		StatusMessage: text(m, "status_message", maxStatusMessageRunes),
		WorkspaceRef:  attributeWorkspace(validWorkspaceRef(m["workspace_ref"]), projectRef),
		ProjectRef:    projectRef,
		Container:     firstText(m, maxLabelRunes, "container", "runtime_name"),
		ContainerID:   uuidField(m, "container_id", "runtime_id"),
		ContainerSlug: slugField(m, "runtime_slug"),
		Package:       firstText(m, maxLabelRunes, "package", "package_name"),
		AccessTier:    token(m, "access_tier"), Subdomain: text(m, "subdomain", maxLabelRunes),
		Mine: boolean(m, "mine"),
		CPUs: number(m, "cpus"), MemoryMB: integer(m, "memory_mb"), StorageGB: integer(m, "storage_gb"),
		CreatedAt: stamp(m, "created_at"), UpdatedAt: stamp(m, "updated_at"), PausedAt: stamp(m, "paused_at"),
		ReadyAt: stamp(m, "ready_at"), LastStartedAt: stamp(m, "last_started_at"), LastStoppedAt: stamp(m, "last_stopped_at"),
		Description:    text(m, "description", maxDescriptionRunes),
		ProvisionPhase: text(m, "provision_phase", maxLabelRunes), InitProgress: initProgress(m["init_progress"]),
		EffectiveAccess: token(m, "effective_access"), AlwaysOn: boolean(m, "always_on"),
		IdleTimeoutMinutes: integer(m, "idle_timeout_minutes"),
	}
	if r.Type == "application" {
		if ns, _ := m["namespace"].(string); namespacePattern.MatchString(ns) {
			r.SecretNamespace = ns
		}
		r.SecretNames = secretNames(m["secret_names"])
	}
	// A teammate's name is not the caller's to learn: owner_name survives only
	// on rows the list route marks mine=true. The detail route has no mine
	// field and the caller's own id is unknown here, so it never shows one.
	if r.Mine != nil && *r.Mine {
		r.OwnerName = text(m, "owner_name", maxLabelRunes)
	}
	if s := slugField(m, "slug"); s != "" {
		r.Slug = s
	}
	return r, true
}

// projectHealth allow-lists, strips and caps one health body.
func projectHealth(body map[string]any) RuntimeHealth {
	m, _ := Strip(Allow(body, healthFields)).(map[string]any)
	h := RuntimeHealth{Health: token(m, "health"), Ready: boolean(m, "ready"), RestartCount: integer(m, "restart_count"),
		CrashReason: text(m, "crash_reason", maxStatusMessageRunes), ExitCode: integer(m, "exit_code")}
	if logs, ok := m["pre_crash_logs"].(string); ok && logs != "" {
		h.PreCrashLogs, h.PreCrashLogsTruncated = cleanBlock(logs, maxPreCrashLogBytes)
	}
	return h
}

// validProjectRef returns v when it is "<workspace>/<repo>" by the argument
// rules (organization compared case-insensitively), else "".
func validProjectRef(v any) string {
	s, _ := v.(string)
	org, repo, ok := strings.Cut(s, "/")
	if !ok || !workspaceRefPattern.MatchString(strings.ToLower(org)) || !repoRefPattern.MatchString(repo) || repo == "." || repo == ".." {
		return ""
	}
	return s
}

func validWorkspaceRef(v any) string {
	s, _ := v.(string)
	if s = strings.ToLower(strings.TrimSpace(s)); workspaceRefPattern.MatchString(s) {
		return s
	}
	return ""
}

// repoOf is the repository part of a valid project_ref.
func repoOf(projectRef string) string {
	_, repo, _ := strings.Cut(projectRef, "/")
	return repo
}

func text(m map[string]any, key string, maxRunes int) string {
	s, _ := m[key].(string)
	return cleanLine(s, maxRunes)
}

func firstText(m map[string]any, maxRunes int, keys ...string) string {
	for _, k := range keys {
		if s := text(m, k, maxRunes); s != "" {
			return s
		}
	}
	return ""
}

func token(m map[string]any, key string) string { return text(m, key, maxTokenRunes) }
func stamp(m map[string]any, key string) string { return text(m, key, maxTimestampRunes) }

func uuidField(m map[string]any, keys ...string) string {
	for _, k := range keys {
		if s, _ := m[k].(string); validUUID(s) {
			return s
		}
	}
	return ""
}

func slugField(m map[string]any, key string) string {
	if s, _ := m[key].(string); slugPattern.MatchString(s) {
		return s
	}
	return ""
}

func boolean(m map[string]any, key string) *bool {
	if b, ok := m[key].(bool); ok {
		return &b
	}
	return nil
}

func number(m map[string]any, key string) *float64 {
	if f, ok := m[key].(float64); ok && !math.IsNaN(f) && !math.IsInf(f, 0) {
		return &f
	}
	return nil
}

// integer accepts a JSON number with no fractional part within int64 range.
func integer(m map[string]any, key string) *int64 {
	f, ok := m[key].(float64)
	if !ok || f != math.Trunc(f) || math.Abs(f) > 1<<53 {
		return nil
	}
	n := int64(f)
	return &n
}

func initProgress(v any) *InitProgress {
	m, ok := v.(map[string]any)
	if !ok {
		return nil
	}
	p := InitProgress{Total: integer(m, "total"), Completed: integer(m, "completed"), Current: text(m, "current", maxNameRunes)}
	if p.Total == nil && p.Completed == nil && p.Current == "" {
		return nil
	}
	return &p
}
