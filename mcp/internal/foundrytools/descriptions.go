package foundrytools

// Tool descriptions, frozen in testdata/foundry-tools-list.json: a change
// here is a change to what connected clients consented to, so the frozen
// test fails until the fixture is updated deliberately.
const (
	descListWorkspaces = "List the Foundry workspaces you belong to.\n\n" +
		"Takes no arguments. Each workspace comes with its ref (the slug to pass as workspace_ref to the " +
		"other tools) and display name. Super-admins see every workspace; a member sees the workspaces " +
		"they belong to; a service-account key has no workspace identity and gets an empty list with a " +
		"reason (identity says which case applies)."
	descListProjects = "List the Projects (repositories) in one Foundry workspace.\n\n" +
		"workspace_ref is the workspace's slug (its Forgejo organization, for example acme). " +
		"Each Project comes with its ref (the repository name, which list_runtimes takes as project_ref), " +
		"its project_ref (<workspace_ref>/<repo>, as Runtimes carry it), description, whether it is private " +
		"and when it was last updated. Visibility is workspace membership: a non-member gets a 403, and a " +
		"member sees the repositories Forgejo lets them see. Call list_workspaces first to find your workspaces, " +
		"then list_runtimes with project_ref for what is deployed in a Project."
	descOpenWorkspacePicker = "Open the Workspace Picker, a compact tree of your Foundry workspaces, their Projects " +
		"and the applications deployed in each; clicking an item inserts its identifier into the chat composer. " +
		"Hosts that render MCP Apps show the picker; others receive the workspace list."
	descOpenClusterStats = "Open Foundry Cluster Stats, a dashboard of the cluster's capacity: node health, CPU and memory " +
		"in use against the cluster total, and Runtime volumes, with refresh and auto-refresh. Takes no arguments; " +
		"the figures are get_capacity's (cluster-wide, across all tenants, cached for a few seconds). " +
		"Hosts that render MCP Apps show the dashboard; others receive the capacity rollup."
	descOpenRuntimes = "Open Foundry Runtimes, a dashboard of one workspace's deployed Runtimes with status, live CPU and " +
		"memory use, and start/stop controls. workspace_ref is optional (defaults to the first of your workspaces); the " +
		"output carries your workspaces for the selector plus that workspace's Runtimes, as list_runtimes returns them " +
		"(agent Runtimes are never shown). Hosts that render MCP Apps show the dashboard; others receive the Runtime list."
	descGetRuntimesMetrics = "Sample the live CPU and memory use of up to 24 Runtimes in one workspace in one call.\n\n" +
		"workspace_ref is the workspace's slug; runtime_ids are Runtime ids from list_runtimes. Each reading carries the " +
		"Runtime's current status, cpu_millicores and memory_mib in use against its requested cpus and memory_mb, or an " +
		"error when the Runtime is not visible in the workspace or compute's metrics route failed. Only Runtimes you can " +
		"see in the workspace are ever sampled. Figures come from the metrics server and can be a few seconds old."
	descOpenApplicationPicker = "Open the Application Picker, a list of every Foundry application deployed in your " +
		"workspaces, each shown with its logo and name (greyed out when it is not running); clicking a running " +
		"application opens it in a new browser tab, and each row has a play/stop control that starts or stops it " +
		"(through start_runtime / stop_runtime, a stop confirmed first). " +
		"Takes no arguments. The output lists each application's name, workspace, project, status and https URL " +
		"(ready ones first; agent Runtimes are never shown). Hosts that render MCP Apps show the picker; others " +
		"receive the application list."
	descGetAppIcons = "The favicons of the ready applications open_application_picker lists, as data: URIs, for " +
		"the Application Picker app to draw (app-only: answers can run to a few MB of base64). Takes no arguments; " +
		"applications without an icon are left out."
	descOpenContainers = "Open Foundry Containers, a browsable catalog of the Containers (runtime definitions) a Runtime " +
		"can be provisioned from, with filter and details; selecting one puts its id in context for create_runtime. " +
		"workspace_ref is optional and only echoed: compute's Container catalog is the same for every workspace. " +
		"Hosts that render MCP Apps show the catalog; others receive the Container list, as list_containers returns it."
	descListRuntimes = "List the Runtimes (workloads) in one Foundry workspace.\n\n" +
		"workspace_ref is the workspace's slug (its Forgejo organization, for example acme). " +
		"Each Runtime comes with its id, name, type, status, container and project_ref " +
		"(<workspace_ref>/<repo>); narrow with project_ref (the repo name), type or status. " +
		"Visibility is workspace membership: every member of the workspace sees every Runtime in it, " +
		"whoever owns it (a non-member gets a 403), and owner names are shown only on your own Runtimes. " +
		"Runtimes that cannot be attributed to a workspace are not listed, and Foundry Agent Runtimes are " +
		"outside this server's scope. Use get_runtime for one Runtime's detail and health; health, " +
		"logs and the usage rollup stay available only for Runtimes you own, while live CPU and memory " +
		"readings are visible to every member. Call list_workspaces first to find your workspaces."
	descGetRuntime = "Get one Runtime's detail and live health.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the Runtime's status, container, sizing and timestamps, plus its pod health " +
		"(ok, starting, stopped, crashed or degraded) with the crash " +
		"reason and the previous container's last log lines after a crash. Visibility is workspace " +
		"membership: every member sees every Runtime in the workspace, but health is only available " +
		"for Runtimes you own (health_error says why otherwise). " +
		"A Runtime outside workspace_ref is reported as not found."
	descGetRuntimeLogs = "Get the most recent log lines of one Runtime.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the last tail lines of the Runtime's pod log (default and maximum 500), capped at " +
		"256 KB with the newest lines kept, control characters removed and secrets scrubbed. " +
		"This is a snapshot, not a stream: call it again for newer lines. You must be a member of " +
		"workspace_ref to look the Runtime up, and compute serves logs only to the Runtime's owner " +
		"(a member who does not own it gets compute's refusal passed through); a " +
		"Runtime outside workspace_ref is reported as not found. A Runtime that is hibernated or " +
		"not yet running has no pod: the result then carries compute's own message and a note."
	descGetRuntimeMetrics = "Get one Runtime's current CPU and memory use and its usage rollup.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the instantaneous CPU (millicores) and memory (MiB) from the cluster's metrics-server " +
		"next to the Runtime's requested limits, plus the usage rollup (runtime minutes). " +
		"A 0 can mean no sample yet as well as idle, and a stopped " +
		"or paused Runtime has no live metrics. Needs the Runtime to be visible to you in workspace_ref, " +
		"otherwise it is reported as not found; the usage rollup is only available for Runtimes you own " +
		"(usage_error says why otherwise). If one half fails the other is still returned."
	descListContainers = "List the Containers (runtime definitions) a Runtime can be provisioned from.\n\n" +
		"workspace_ref is the workspace's slug; it is validated and echoed for a uniform contract, " +
		"but compute's Container catalog is the same for every workspace. Each Container comes with its " +
		"id, slug, name, description, status (ready, building or failed: only ready ones can be provisioned), " +
		"app_port, supported_types (the Runtime types it supports) and supports_pause. Image references, " +
		"Dockerfiles and build logs are never returned."
	descGetCapacity = "Get the Foundry cluster's capacity rollup.\n\n" +
		"Takes no arguments. Returns the node count (ready and total), CPU cores and memory in use against " +
		"the cluster total, and the number and provisioned size of Runtime volumes. The figures are " +
		"cluster-wide aggregates across all tenants, not limited to your Runtimes, and cached for a few " +
		"seconds. They come from Prometheus; when it is down compute still answers with all zeros, " +
		"which metrics_available=false flags (an empty cluster is not what zeros mean)."
	descGetQuota = "Get your Foundry Runtime quota: running counts against the per-type caps.\n\n" +
		"workspace_ref is the workspace's slug, validated for a uniform contract; the quota itself is per " +
		"caller in compute, not per workspace, so the same numbers come back for every workspace. Returns, " +
		"for development, application and model Runtimes, the cap (limits), how many you have running " +
		"and how many more you may start (remaining, null when that type is unlimited), plus whether " +
		"workload pausing is enabled and its maximum minutes. An admin is unlimited. The check is advisory: " +
		"starting a Runtime is re-checked by compute. A service-account key has no running Runtimes of its own, " +
		"so its counts are 0."
)

// descListDeploys describes the Phase 4 deploy-history read tool.
const descListDeploys = "List an application Runtime's recent deploys, newest first.\n\n" +
	"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. Returns at most the " +
	"last 5 deploys, each with sha, ref, at and an optional note (for example rollback); pass a sha to " +
	"rollback_runtime. Compute decides whether you may (the Runtime's owner or a super-admin; a non-owner's " +
	"refusal is passed through). A Runtime outside workspace_ref, or an Agent Runtime, is reported as not found."

// descGetAppURL describes the application URL read tool.
const descGetAppURL = "Get the URL where an application Runtime is served.\n\n" +
	"workspace_ref is the workspace's slug and runtime_id the id list_runtimes or create_runtime returned. " +
	"Application Runtimes only: the URL is https://<subdomain>.<apps domain>; when the Runtime is ready the " +
	"server confirms it with compute (verified=true), otherwise it is where the app will be once ready. " +
	"access says who can open it (private: the owner; workspace: members after signing in to Catalyst; " +
	"authenticated: any Catalyst login; public: anyone). Development Runtimes are refused: they open through " +
	"the portal with a session credential this server never returns. A Runtime outside workspace_ref, or an " +
	"Agent Runtime, is reported as not found."
