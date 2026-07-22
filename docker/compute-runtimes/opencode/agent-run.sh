#!/bin/bash
# Headless opencode run-to-completion (spec 0caa3c5e · opencode-p1-t2).
#
# Runs the injected CATALYST_AGENT_PROMPT (or CATALYST_AGENT_PROMPT_FILE) as a
# single NON-INTERACTIVE opencode turn, to completion, using the baked gateway +
# MCP config (no user-supplied key). No TUI, no `opencode serve`, no ingress.
# Captures the agent's final output and exits with a meaningful status code:
#     0   completed
#     2   no prompt provided
#     124 killed at CATALYST_AGENT_TIMEOUT (wall-clock budget)
#     *   underlying opencode failure
#
# This process is the container's PID 1 (k8s Job pod). The final output + exit
# code are written to the pod's terminationMessage so the compute reconciler can
# capture the result even after the pod is gone; full output stays in pod logs.
set -uo pipefail

TERMLOG="${AGENT_TERMINATION_LOG:-/dev/termination-log}"
OUT="/tmp/agent-output.txt"
: > "$OUT" 2>/dev/null || true

log() { echo "[agent-run] $*"; }

# k8s caps the terminationMessage at ~4KiB — write a bounded tail so the
# reconciler always gets the final chunk + the exit code/state.
write_termlog() {
    local code="$1" state="$2"
    {
        echo "state=${state}"
        echo "exit_code=${code}"
        echo "---"
        tail -c 3072 "$OUT" 2>/dev/null || true
    } > "$TERMLOG" 2>/dev/null || true
}

# --- Resolve the prompt (mounted file wins for large prompts, else env) ------
PROMPT=""
if [[ -n "${CATALYST_AGENT_PROMPT_FILE:-}" && -f "${CATALYST_AGENT_PROMPT_FILE}" ]]; then
    PROMPT="$(cat "${CATALYST_AGENT_PROMPT_FILE}")"
elif [[ -n "${CATALYST_AGENT_PROMPT:-}" ]]; then
    PROMPT="${CATALYST_AGENT_PROMPT}"
fi
if [[ -z "${PROMPT//[[:space:]]/}" ]]; then
    log "no CATALYST_AGENT_PROMPT / CATALYST_AGENT_PROMPT_FILE provided"
    echo "ERROR: no agent prompt provided" | tee -a "$OUT" >/dev/null
    write_termlog 2 "failed"
    exit 2
fi

# --- Headless guardrail preamble: no human → REFUSE shared-lake mutation -----
read -r -d '' HEADLESS_PREAMBLE <<'EOF' || true
[HEADLESS MODE — no interactive human is present]
You were spawned non-interactively by an automated Reaction. There is NOBODY to
confirm anything with, so the Foundry "confirm before mutating a shared lake
table" rule becomes REFUSE: do NOT run DROP, DELETE, INSERT OVERWRITE, UPDATE,
ALTER, TRUNCATE, or any schema/partition change against a shared lake table.
Write ONLY into your own project's namespace. If the task requires a shared-lake
mutation, do not perform it — state that you cannot in headless mode. Never
print or exfiltrate the injected credentials. Your LAST message is captured as
the run result, so end with a clear final answer.

--- TASK ---
EOF
FULL_PROMPT="${HEADLESS_PREAMBLE}
${PROMPT}"

# --- Wall-clock budget. Job.activeDeadlineSeconds is the hard k8s enforcer;
#     this `timeout` is defense-in-depth so the process self-terminates first. -
TIMEOUT_RAW="${CATALYST_AGENT_TIMEOUT:-900}"
TIMEOUT_SECS="${TIMEOUT_RAW%s}"
[[ "$TIMEOUT_SECS" =~ ^[0-9]+$ ]] || TIMEOUT_SECS=900

# Stream the output file to pod logs live while the run proceeds.
touch "$OUT"
tail -n +1 -f "$OUT" & TAILPID=$!

CHILD=0
cleanup_tail() { kill "$TAILPID" 2>/dev/null || true; }

# Handle a termination signal (timeout kill / pod delete): forward it to the
# child, flush a partial result, and exit with the timeout code.
on_term() {
    log "received termination signal — flushing partial output"
    { echo ""; echo "[killed at CATALYST_AGENT_TIMEOUT=${TIMEOUT_SECS}s]"; } >> "$OUT" 2>/dev/null || true
    [[ "$CHILD" != 0 ]] && kill -TERM "$CHILD" 2>/dev/null || true
    write_termlog 124 "timeout"
    cleanup_tail
    exit 124
}
trap on_term TERM INT

# The runtime user owns the working copy (cloned by the init container).
chown -R 1000:1000 /home/workspace 2>/dev/null || true

log "starting headless opencode run (timeout=${TIMEOUT_SECS}s)"

# `opencode run <message>` executes one message non-interactively and prints the
# assistant's final response to stdout. Provider (gateway) + MCP come from the
# baked OPENCODE_CONFIG — no user key. Run as the unprivileged workspace user;
# background it so the TERM trap can fire while we `wait`.
timeout --signal=TERM --kill-after=15 "${TIMEOUT_SECS}s" \
    gosu workspace bash -lc 'cd /home/workspace && exec opencode run "$1"' _ "$FULL_PROMPT" \
    >> "$OUT" 2>&1 &
CHILD=$!
wait "$CHILD"
CODE=$?
cleanup_tail

if [[ "$CODE" == 124 || "$CODE" == 137 ]]; then
    log "run TIMED OUT (exit ${CODE})"
    write_termlog 124 "timeout"
    exit 124
elif [[ "$CODE" == 0 ]]; then
    log "run COMPLETED"
    write_termlog 0 "completed"
    exit 0
else
    log "run FAILED (exit ${CODE})"
    write_termlog "$CODE" "failed"
    exit "$CODE"
fi
