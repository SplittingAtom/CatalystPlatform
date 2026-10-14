#!/usr/bin/env python3
"""A scripted stand-in for `pi --mode rpc` used by the driver tests.

Speaks the real wire protocol (LF-delimited JSON, id-correlated responses,
session events, the extension-UI subprotocol) with deterministic behaviour:

* prompt "hello ..."      → streams two text deltas, then settles
* prompt "tool ..."       → emits a catalyst.approval confirm request, waits for
                            the extension_ui_response; allow → tool runs and
                            text follows; deny → tool blocked, text follows
* prompt "slow ..."       → streams deltas with a delay (interleaving tests)
* prompt "crash"          → exits the process mid-turn
* prompt "/..." commands  → disposition handled, no run
* get_state / get_session_stats / get_messages / abort / steer / new_session
"""

import json
import os
import sys
import threading
import time

SESSION_ID = "no-session"
for i, a in enumerate(sys.argv):
    if a == "--session-id" and i + 1 < len(sys.argv):
        SESSION_ID = sys.argv[i + 1]
    if a == "--session" and i + 1 < len(sys.argv):
        SESSION_ID = sys.argv[i + 1]
    if a == "--fork" and i + 1 < len(sys.argv):
        FORKED_FROM = sys.argv[i + 1]

_lock = threading.Lock()
_tokens = {"input": 0, "output": 0}
_model = {"id": "catalyst/code", "provider": "catalyst"}
_messages: list = []
_pending_ui: dict = {}
_aborted = threading.Event()


def emit(obj):
    with _lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def respond(cmd, success=True, data=None, error=None):
    rec = {"type": "response", "command": cmd["type"], "success": success}
    if "id" in cmd:
        rec["id"] = cmd["id"]
    if data is not None:
        rec["data"] = data
    if error:
        rec["error"] = error
    emit(rec)


def usage():
    return {"input": _tokens["input"], "output": _tokens["output"], "cacheRead": 0, "cacheWrite": 0,
            "totalTokens": _tokens["input"] + _tokens["output"],
            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}}


def stream_text(text, delay=0.0):
    emit({"type": "message_start", "message": {"role": "assistant", "content": [], "stopReason": "pending"}})
    for i, word in enumerate(text.split(" ")):
        if _aborted.is_set():
            break
        delta = word + ("" if i == len(text.split(" ")) - 1 else " ")
        _tokens["output"] += 1
        emit({"type": "message_update", "usage": usage(),
              "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": delta}})
        if delay:
            time.sleep(delay)
    msg = {"role": "assistant", "content": [{"type": "text", "text": text}], "stopReason": "stop"}
    _messages.append(msg)
    emit({"type": "message_end", "message": msg})


def run_turn(message):
    _aborted.clear()
    _tokens["input"] += len(message.split())
    _messages.append({"role": "user", "content": message})
    emit({"type": "agent_start"})
    emit({"type": "turn_start"})
    if message.startswith("crash"):
        emit({"type": "message_update", "usage": usage(),
              "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "about to"}})
        os._exit(3)
    if message.startswith("tool"):
        call_id = "call_" + SESSION_ID[:4]
        ui_id = "ui-" + call_id
        envelope = {"v": 1, "toolCallId": call_id, "tool": "bash", "args": {"command": "touch x"},
                    "risk": {"readOnly": False, "destructive": True, "openWorld": True, "hintsPresent": True},
                    "timeoutMs": 1000}
        ev = threading.Event()
        _pending_ui[ui_id] = {"event": ev, "confirmed": None}
        emit({"type": "extension_ui_request", "id": ui_id, "method": "confirm", "title": "catalyst.approval",
              "message": json.dumps(envelope), "timeout": 1000})
        ev.wait(timeout=1.5)
        allowed = _pending_ui.pop(ui_id)["confirmed"] is True
        if allowed:
            emit({"type": "tool_execution_start", "toolCallId": call_id, "toolName": "bash", "args": {"command": "touch x"}})
            emit({"type": "tool_execution_end", "toolCallId": call_id, "toolName": "bash",
                  "result": {"content": [{"type": "text", "text": "ok"}], "details": {}}, "isError": False})
            stream_text("tool done for " + SESSION_ID)
        else:
            emit({"type": "tool_execution_start", "toolCallId": call_id, "toolName": "bash", "args": {"command": "touch x"}})
            emit({"type": "tool_execution_end", "toolCallId": call_id, "toolName": "bash",
                  "result": {"content": [{"type": "text", "text": "bash was not approved"}], "details": {}}, "isError": True})
            stream_text("tool blocked for " + SESSION_ID)
    elif message.startswith("policy-deny"):
        call_id = "call_pd_" + SESSION_ID[:4]
        emit({"type": "tool_execution_start", "toolCallId": call_id, "toolName": "write", "args": {"path": "/home/workspace/x.txt", "content": "x"}})
        emit({"type": "tool_execution_end", "toolCallId": call_id, "toolName": "write",
              "result": {"content": [{"type": "text", "text": "write denied: write is not allow-listed; headless sessions deny instead of asking"}], "details": {}},
              "isError": True})
        stream_text("done")
    elif message.startswith("remember"):
        call_id = "call_mem_" + SESSION_ID[:4]
        note = {"type": "project", "title": "Perf", "body": "p95 is 1 s"}
        emit({"type": "tool_execution_start", "toolCallId": call_id, "toolName": "remember", "args": note})
        emit({"type": "tool_execution_end", "toolCallId": call_id, "toolName": "remember",
              "result": {"content": [{"type": "text", "text": "Remembered 'Perf' (project)."}], "details": {"memory": note}}, "isError": False})
        stream_text("noted for " + SESSION_ID)
    elif message.startswith("artifact"):
        call_id = "call_art_" + SESSION_ID[:4]
        html = "<html><body><h1>chart</h1></body></html>"
        emit({"type": "tool_execution_start", "toolCallId": call_id, "toolName": "create_artifact",
              "args": {"kind": "html", "title": "Chart", "content": html}})
        emit({"type": "tool_execution_end", "toolCallId": call_id, "toolName": "create_artifact",
              "result": {"content": [{"type": "text", "text": "Artifact 'Chart' (html, 41 bytes) created"}],
                         "details": {"artifact": {"kind": "html", "title": "Chart", "content": html, "bytes": 41, "language": None}}},
              "isError": False})
        stream_text("made a chart for " + SESSION_ID)
    elif message.startswith("dialog"):
        # a foreign extension dialog the adapter must cancel rather than leave hanging
        ui_id = "ui-sel-" + SESSION_ID[:4]
        ev = threading.Event()
        _pending_ui[ui_id] = {"event": ev, "confirmed": None, "cancelled": False}
        emit({"type": "extension_ui_request", "id": ui_id, "method": "select", "title": "Pick one", "options": ["a", "b"]})
        ev.wait(timeout=1.5)
        state = _pending_ui.pop(ui_id)
        stream_text(("dialog cancelled" if state.get("cancelled") else "dialog hung") + " for " + SESSION_ID)
    elif message.startswith("slow"):
        stream_text("slow reply from " + SESSION_ID + " one two three four", delay=0.05)
    elif message.startswith("which model"):
        stream_text("model=" + _model["id"])
    else:
        stream_text("echo from " + SESSION_ID + ": " + message)
    emit({"type": "turn_end", "message": _messages[-1], "toolResults": []})
    emit({"type": "agent_end", "messages": [], "willRetry": False})
    emit({"type": "agent_settled"})


_running = threading.Event()


def handle(cmd):
    t = cmd.get("type")
    if t == "prompt":
        msg = cmd.get("message", "")
        if msg.startswith("/ui-command"):
            # like a real extension command: the prompt response is sent only
            # after the handler (which awaits a confirm) finishes
            def _cmd():
                ui_id = "ui-cmd-" + SESSION_ID[:4]
                ev = threading.Event()
                _pending_ui[ui_id] = {"event": ev, "confirmed": None}
                emit({"type": "extension_ui_request", "id": ui_id, "method": "confirm", "title": "catalyst.approval",
                      "message": json.dumps({"v": 1, "toolCallId": "selftest", "tool": "selftest", "args": {}, "risk": {}}),
                      "timeout": 1000})
                ev.wait(timeout=1.5)
                ok = _pending_ui.pop(ui_id)["confirmed"] is True
                emit({"type": "extension_ui_request", "id": ui_id + "-n", "method": "notify",
                      "message": f"selftest: {'approved' if ok else 'denied'}", "notifyType": "info"})
                respond(cmd, data={"disposition": "handled"})
            threading.Thread(target=_cmd, daemon=True).start()
            return
        if msg.startswith("/"):
            respond(cmd, data={"disposition": "handled"})
            return
        if _running.is_set() and not cmd.get("streamingBehavior"):
            respond(cmd, success=False, error="Agent is streaming; specify streamingBehavior")
            return
        respond(cmd, data={"disposition": "started"})

        def _run():
            _running.set()
            try:
                run_turn(msg)
            finally:
                _running.clear()
        threading.Thread(target=_run, daemon=True).start()
    elif t == "steer":
        respond(cmd, data={"disposition": "queued"})
    elif t == "abort":
        _aborted.set()
        for p in list(_pending_ui.values()):
            p["cancelled"] = True; p["event"].set()
        # real pi waits for idle before responding
        for _ in range(50):
            if not _running.is_set():
                break
            time.sleep(0.05)
        respond(cmd)
    elif t == "get_available_models":
        respond(cmd, data={"models": [{"id": "catalyst/code", "provider": "catalyst"}, {"id": "catalyst/fast", "provider": "catalyst"},
                                      {"id": "catalyst/code", "provider": "catalyst-anthropic"}]})
    elif t == "set_model":
        if not str(cmd.get("modelId", "")).startswith("catalyst/"):
            respond(cmd, success=False, error=f"Model not found: {cmd.get('provider')}/{cmd.get('modelId')}")
        else:
            _model.update({"id": cmd["modelId"], "provider": cmd.get("provider", "catalyst")})
            respond(cmd, data=dict(_model))
    elif t == "get_state":
        respond(cmd, data={"model": dict(_model), "thinkingLevel": "off",
                           "isStreaming": _running.is_set(), "isCompacting": False, "sessionId": SESSION_ID,
                           "sessionFile": f"/sessions/{SESSION_ID}.jsonl", "messageCount": len(_messages),
                           "pendingMessageCount": 0})
    elif t == "get_session_stats":
        respond(cmd, data={"sessionId": SESSION_ID, "tokens": {**usage(), "total": usage()["totalTokens"]},
                           "cost": 0.0, "userMessages": 1, "assistantMessages": 1, "toolCalls": 0,
                           "toolResults": 0, "totalMessages": len(_messages)})
    elif t == "get_messages":
        respond(cmd, data={"messages": list(_messages)})
    elif t == "new_session":
        respond(cmd, data={"cancelled": False})
    elif t == "extension_ui_response":
        p = _pending_ui.get(cmd.get("id"))
        if p is not None:
            p["confirmed"] = bool(cmd.get("confirmed")) and not cmd.get("cancelled")
            p["cancelled"] = bool(cmd.get("cancelled"))
            p["event"].set()
    else:
        respond(cmd, success=False, error=f"unknown command: {t}")


def main():
    if os.environ.get("FAKE_PI_FAIL_START"):
        sys.stderr.write("fake pi: refusing to start\n")
        sys.exit(2)
    for raw in sys.stdin.buffer:
        line = raw.rstrip(b"\r\n")
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as e:
            emit({"type": "response", "command": "parse", "success": False, "error": f"Failed to parse command: {e}"})
            continue
        handle(cmd)


if __name__ == "__main__":
    main()
