package foundrytools

// Descriptions of the task tools (CAT-393), frozen like every other in
// testdata/foundry-tools-list.json. Each says what the tool changes, who it
// affects and what to call next; the mutating ones stay within the bound
// TestMutationDescriptionsAreBounded sets.
const (
	descGetDeployment = "Report the state of a deployed model or application: the one tool to poll after any deploy.\n\n" +
		"Name it by workspace_ref, project_ref, kind (model or app) and name. Returns state (none, deploying, running, " +
		"failed or stopped), access and whether it is shared, url, health, what is serving now, and operation: the " +
		"deploy, rollback or creation you pass as operation_id, or the latest one, with its step and, when it failed, " +
		"the reason and the last log lines. While operation.done is false, call this again every 10 seconds; it never " +
		"waits itself. next says what to call when it is done. Read-only. You must be able to see the project " +
		"(a non-member is refused)."
	descDeployModel = "Deploy a model file from a project commit as a private endpoint. Returns at once.\n\n" +
		"Push the file to the project first (git, default path models/<name>/model.tar.gz: an MLflow model directory " +
		"as tar.gz, with a signature). Give workspace_ref, project_ref and name; path, ref and resource_profile are " +
		"optional. Registers the file at that commit, validates it and deploys it. A new model is created private: " +
		"only you can call it, through test_model and from applications you own. An existing private model gets the " +
		"new version without downtime. Refuses a shared model: use release_update. Returns operation.id; next call " +
		"get_deployment (kind=model) until operation.done, then test_model. Needs write access to the project. " +
		"Limited per caller (2 at a time, 10 a minute)."
	descTestModel = "Send sample records to a deployed model and return its predictions.\n\n" +
		"records is 1-100 objects of column name to value, as the model's signature names them; proba=true returns " +
		"class probabilities. Works on a private model for its owner only. Returns predictions in the records' " +
		"order, the model version and a request id. A wrong column or type is refused with the expected columns: " +
		"fix the records and call again. If the model is not serving, call get_deployment (kind=model). Changes " +
		"nothing; the call is written to the inference log. Answers within 30 seconds. Limited per caller (2 at a " +
		"time, 10 a minute)."
	descDeployApp = "Create a private web application from a project, or deploy a new commit to it. Returns at once.\n\n" +
		"Push the code first (git). Give workspace_ref, project_ref and name. If the application does not exist it " +
		"is created private (only you can open it) from the project's default branch; command, port and health " +
		"path come from the repository's foundry.yaml; container (default python-app) and subdomain are optional. " +
		"If it exists and is private, ref (default main) is deployed: a failed dependency install leaves the " +
		"running version serving. Refuses a shared application: use release_update. Next call get_deployment " +
		"(kind=app) until operation.done; url is where it serves. Only its owner can update an application. " +
		"Limited per caller (2 at a time, 10 a minute)."
	descRollbackDeployment = "Return a private model or application to an earlier version. Returns at once.\n\n" +
		"Name it by workspace_ref, project_ref, kind and name. For a model, version is the number to return to " +
		"(default: the version served before); for an app, sha is a commit among its last 5 deploys (default: the " +
		"previous deploy). The version serving now is replaced. Refuses a shared target: use release_update with " +
		"action=rollback. Next call get_deployment until operation.done. Limited per caller (2 at a time, 10 a minute)."
	descShareDeployment = "Change who can use a deployed model or application. Ask the person first.\n\n" +
		"access is private (only the owner) or workspace (every member of the workspace; for a model, every " +
		"application and notebook in it); an app also takes authenticated (anyone with a Catalyst login) or public " +
		"(anyone on the internet; workspace admins only, where the platform allows it). Takes effect within " +
		"seconds, in both directions: opening exposes it to those people, private cuts everyone else off. Only the " +
		"owner may change it. Returns the previous and new access in plain words. After sharing, update it with " +
		"release_update. Limited per caller (2 at a time, 10 a minute)."
	descReleaseUpdate = "Deploy to, or roll back, a model or application that is already shared. Ask the person first.\n\n" +
		"Other people are using the target, and this replaces what they use. action is deploy (default: ref, and " +
		"for a model path, as deploy_model and deploy_app take them) or rollback (version for a model, sha for an " +
		"app). Refuses a private target: use deploy_model, deploy_app or rollback_deployment. Returns at once with " +
		"operation.id; next call get_deployment until operation.done. A failed model version or dependency install " +
		"leaves the present version serving. Limited per caller (2 at a time, 10 a minute)."
	descDeleteDeployment = "Permanently delete a deployed model or application. Ask the person first.\n\n" +
		"For an app: stops it and destroys its volume and URL. For a model: removes its endpoint and keys, then " +
		"every registered version and their stored files. Code and model files in the project's repository are " +
		"not touched; nothing else can be undone. Without confirm=true nothing is sent and the answer says exactly " +
		"what would be removed and who uses it. If a model's files could not all be removed, the answer says so: " +
		"call it again, repeating is safe. Returns deleted=true. Limited per caller (2 at a time, 10 a minute)."
)
