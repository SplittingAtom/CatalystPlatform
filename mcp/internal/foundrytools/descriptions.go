package foundrytools

// Tool descriptions, frozen in testdata/foundry-tools-list.json: a change
// here is a change to what connected clients consented to, so the frozen
// test fails until the fixture is updated deliberately.
const (
	descListRuntimes = "List the Runtimes (workloads) in one Foundry workspace.\n\n" +
		"workspace_ref is the workspace's slug (its Forgejo organization, for example acme). " +
		"Each Runtime comes with its id, name, type, status, container and project_ref " +
		"(<workspace_ref>/<repo>); narrow with project_ref (the repo name), type or status. " +
		"Visibility is the compute API's own: Runtimes you own plus Runtimes shared with you " +
		"through a group grant, so a teammate's Runtime without a grant is not listed. " +
		"Agent Runtimes are attributed to their workspace; other Runtimes created without a " +
		"project are not listed. Use get_runtime for one Runtime's detail and health."
	descGetRuntime = "Get one Runtime's detail and live health.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the Runtime's status, container, sizing, timestamps and, for agents, the run " +
		"state, plus its pod health (ok, starting, stopped, crashed or degraded) with the crash " +
		"reason and the previous container's last log lines after a crash. Visibility is the " +
		"compute API's own: Runtimes you own or that are shared with you through a group grant; " +
		"health is only available for Runtimes you own (health_error says why otherwise). " +
		"A Runtime outside workspace_ref is reported as not found."
	descGetRuntimeLogs = "Get the most recent log lines of one Runtime.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the last tail lines of the Runtime's pod log (default and maximum 500), capped at " +
		"256 KB with the newest lines kept, control characters removed and secrets scrubbed. " +
		"This is a snapshot, not a stream: call it again for newer lines. The Runtime must be " +
		"visible to you (one you own or that is shared with you through a group grant), and a " +
		"Runtime outside workspace_ref is reported as not found. A Runtime that is hibernated or " +
		"not yet running has no pod: the result then carries compute's own message and a note."
	descGetRuntimeMetrics = "Get one Runtime's current CPU and memory use and its usage rollup.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. " +
		"Returns the instantaneous CPU (millicores) and memory (MiB) from the cluster's metrics-server " +
		"next to the Runtime's requested limits, plus the usage rollup (runtime minutes and, for " +
		"agent runs, model token counts). A 0 can mean no sample yet as well as idle, and a stopped " +
		"or paused Runtime has no live metrics. Needs the Runtime to be visible to you in workspace_ref, " +
		"otherwise it is reported as not found; the usage rollup is only available for Runtimes you own " +
		"(usage_error says why otherwise). If one half fails the other is still returned."
)
