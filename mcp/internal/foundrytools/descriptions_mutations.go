package foundrytools

// Descriptions of the Phase 2 mutation tools (F4), frozen like the read
// tools' in testdata/foundry-tools-list.json.
const (
	descStartRuntime = "Start (resume) a stopped Runtime.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. Compute decides " +
		"whether you may: it needs editor access to the Runtime (its owner, or a group grant), and the Runtime " +
		"must be stopped or in error; otherwise, or while it is already starting, compute's refusal is passed " +
		"through. Returns the Runtime as compute answered (status starting). The Runtime is looked up in " +
		"workspace_ref first: one outside it, or a Foundry Agent Runtime, is reported as not found and nothing " +
		"is sent. Mutations are limited per caller (by default 2 at a time and 10 a minute); past that the call " +
		"fails with a retryable error."
	descStopRuntime = "Stop a running Runtime.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. Stopping tears the " +
		"Runtime's pod down and revokes its Model Gateway key; its volume is kept, so start_runtime resumes it, " +
		"but any open session in it ends. Compute decides whether you may: it needs editor access to the Runtime " +
		"and refuses a locked one. Stopping a Runtime you own needs confirm_self=true, since it may be the one " +
		"this session runs in; without it nothing is sent. A Runtime outside workspace_ref, or a Foundry Agent " +
		"Runtime, is reported as not found and nothing is sent. Compute's refusals are passed through. Mutations " +
		"are limited per caller (by default 2 at a time and 10 a minute); past that the call fails with a " +
		"retryable error."
	descHibernateRuntime = "Hibernate a Runtime: stop it and keep its volume, so start_runtime resumes it.\n\n" +
		"workspace_ref is the workspace's slug and runtime_id the id list_runtimes returned. For development " +
		"Runtimes this is the same as stop_runtime: the pod goes, any open session in it ends. Application " +
		"Runtimes cannot be hibernated (compute's 409 is passed through; use stop_runtime). Compute decides " +
		"whether you may: it needs editor access to the Runtime. Hibernating a Runtime you own needs " +
		"confirm_self=true, since it may be the one this session runs in; without it nothing is sent. A Runtime " +
		"outside workspace_ref, or a Foundry Agent Runtime, is reported as not found and nothing is sent. " +
		"Mutations are limited per caller (by default 2 at a time and 10 a minute); past that the call fails " +
		"with a retryable error."
	descCreateRuntime = "Create (provision) a development or application Runtime for a Project.\n\n" +
		"project_ref (required) is a repository in workspace_ref, cloned into the Runtime; the Runtime is named " +
		"<workspace>-<project>--<label> (label, else name slugged) so it shows on the portal's Project page. " +
		"container_id is a ready Container from list_containers. Public repositories only: no Git token is " +
		"sent, so a private repository fails to clone and the Runtime starts without the repo. " +
		"Your workspace membership is checked first (a non-member gets compute's refusal and nothing is " +
		"created); compute then checks your module permission and per-type running caps (see get_quota), " +
		"passing its refusals, quota (429) included, through. Returns the new Runtime, pending or provisioning. Foundry Agent and " +
		"model Runtimes cannot be created here. Mutations are limited per caller (by default 2 at a time and " +
		"10 a minute)."
)
