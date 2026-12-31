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
		"project_ref (required) is a repository in workspace_ref, cloned into the Runtime with a short-lived " +
		"read-only token of your Foundry identity. The Runtime is named <workspace>-<project>--<label> (label, else " +
		"name slugged). container_id comes from list_containers. A non-member of the workspace is refused and " +
		"nothing is created; compute then checks your module permission and running caps (get_quota) and its " +
		"refusals, quota (429) included, pass through. secret_names gives an application a credential nobody " +
		"handles: pass names only, never a password. Another tool, such as Isotope's, writes those Secrets into " +
		"the returned secret_namespace, and the application waits for them. Returns the new Runtime (pending or " +
		"provisioning). Agent and model Runtimes cannot be created here. Limited per caller (2 at a time, 10 a minute)."
	descCreateWorkspace = "Create a Foundry workspace.\n\n" +
		"name is the workspace's slug: 2-40 characters, lower case letters, digits and '-', starting with a " +
		"letter. Compute decides whether you may and whether the name is free (its refusals, such as a taken " +
		"name, are passed through); you become the workspace's owner. Returns the workspace ref, name and owner. " +
		"Next call create_project to add a Project to it. Mutations are limited per caller (by default 2 at a " +
		"time and 10 a minute); past that the call fails with a retryable error."
	descCreateProject = "Create a Project (a Git repository) in a workspace.\n\n" +
		"workspace_ref is the workspace's slug; name is the repository name (letters, digits, '.', '_' and '-', " +
		"at most 100); private defaults to true; description is at most 500 characters. Compute decides whether " +
		"you may (workspace membership; a non-member's refusal, and a taken name, are passed through). Returns " +
		"the Project and its clone URL. Next call write_project_files to add code, then create_runtime with " +
		"project_ref=<name>. Mutations are limited per caller (by default 2 at a time and 10 a minute); past " +
		"that the call fails with a retryable error."
	descWriteProjectFiles = "Commit file changes to a Project in one Git commit.\n\n" +
		"files is 1-100 entries of {path, content, encoding (utf-8 default, or base64), operation (write " +
		"default, or delete; a delete carries no content)}. Paths are relative (1-1024 characters, no leading " +
		"'/', no backslash, no . or .. segment, unique); the decoded total is at most 4 MiB. message (at most " +
		"500 characters) and branch (default main) are optional. Overwrites and deletes files without " +
		"confirmation. Compute decides whether you may (membership; refusals are passed through). Returns the " +
		"commit sha and each file's outcome. Next call create_runtime. Mutations are limited per caller (by " +
		"default 2 at a time and 10 a minute); past that the call fails with a retryable error."
)

// Descriptions of the Phase 4 tools (deploy and manage Runtimes).
const (
	descDeployRuntime = "Deploy a branch, tag or commit of a Project to a running application Runtime.\n\n" +
		"After write_project_files, a running application does not pick up the new commit until you deploy it: " +
		"call deploy_runtime with ref=main (or a tag/sha). ref is 1-200 characters, no whitespace, not starting " +
		"with '-'. Compute checks the ref out, syncs dependencies, records the commit and restarts the pod; " +
		"application Runtimes only. Compute decides whether you may (the Runtime's owner or a super-admin); " +
		"refusals are passed through. Returns the ref, commit_sha and recent history (see list_deploys; undo " +
		"with rollback_runtime). A Runtime outside workspace_ref, or an Agent Runtime, is not found. " +
		"Mutations are limited per caller (by default 2 at a time and 10 a minute)."
	descRollbackRuntime = "Roll an application Runtime back to a previous deploy.\n\n" +
		"sha is optional (4-64 hex characters, from list_deploys): default the previous deploy; it must be among " +
		"the last 5 deploys. Compute decides whether you may (the Runtime's owner or a super-admin) and passes " +
		"refusals through (for example when there is no previous deploy). Restarts the pod; returns the " +
		"restored ref, commit_sha and history. A Runtime outside workspace_ref, or an Agent Runtime, is not " +
		"found. Mutations are limited per caller (by default 2 at a time and 10 a minute); past that the call " +
		"fails with a retryable error."
	descDeleteRuntime = "Permanently delete a Runtime.\n\n" +
		"Destroys the Runtime's volume and any app URL; this cannot be undone. Without confirm=true nothing is " +
		"sent and the refusal names the Runtime. Compute decides whether you may (the Runtime's owner or a " +
		"super-admin); refusals are passed through. Returns the Runtime's name and deleted=true. A Runtime " +
		"outside workspace_ref, or an Agent Runtime, is not found. Mutations are limited per caller (by " +
		"default 2 at a time and 10 a minute); past that the call fails with a retryable error."
	descUpgradeRuntime = "Upgrade a Runtime to a newer version of its Container.\n\n" +
		"version_id is optional (a Container version UUID): default the latest. The Runtime's volume is " +
		"kept and the pod restarts. Compute decides whether you may (the Runtime's owner or a super-admin); " +
		"refusals are passed through. Returns the version id and number and whether the volume was retained; " +
		"image references are never returned. A Runtime outside workspace_ref, or an Agent Runtime, is not " +
		"found. Mutations are limited per caller (by default 2 at a time and 10 a minute)."
	descUpdateRuntime = "Change a Runtime's start command, port, health path, Secrets or sizing.\n\n" +
		"Give at least one of app_command (at most 4000 characters), app_port (1-65535), app_health_path " +
		"(starts with /), cpus (above 0, at most 64), memory_mb (128-262144), secret_names (applications: the whole " +
		"list of Secret names it reads as environment variables, never values; write the Secret into the " +
		"application's secret_namespace first, see get_runtime); only the fields given change. A changed Secret " +
		"is read at the next start. " +
		"Compute decides whether you may (the Runtime's owner or a super-admin) and whether the pod is " +
		"re-rolled now or the values apply on next start (rolled). Returns the Runtime. A Runtime outside " +
		"workspace_ref, or an Agent Runtime, is not found. Mutations are limited per caller (by default 2 " +
		"at a time and 10 a minute); past that the call fails with a retryable error."
)
