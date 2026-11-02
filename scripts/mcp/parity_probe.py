"""Side-by-side parity probe: the same tools/call on two MCP servers.

Calls every one of the 18 Python-era tools on endpoint A (the Python
mcp_server) and endpoint B (the Go server) with the same credential, at
protocol 2025-11-25 (one session per call, like Kobe's proxy), and compares:

  * the text block, byte for byte;
  * structuredContent, after mapping Python's {"error": true, status_code,
    detail} to the Go shape {status_code, detail};
  * isError (Go sets it on REST >= 400; Python never did — reported, expected).

Write tools are called with inputs the API refuses before any side effect
(unknown streams -> 403, empty feature views -> 422). The key is read from
$MCP_PROBE_KEY and sent as Authorization: Bearer; it is never printed.

    MCP_PROBE_KEY=pk_live_… python scripts/mcp/parity_probe.py \
        --a https://catalyst-api.atom.splittingatom.io/mcp/ --b http://127.0.0.1:18819/mcp
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

PROTOCOL = "2025-11-25"
NOPE = "mcpgate:nonexistent"

CALLS: list[tuple[str, dict]] = [
    ("ack_group", {"stream": NOPE, "group": "nogroup", "entry_ids": ["0-1"]}),
    ("build_training_set", {"name": "mcp_gate_never", "spine_sql": "SELECT 1 AS id, now() AS ts",
                            "timestamp_column": "ts", "views": [], "output_namespace": "nope.nope",
                            "output_table": "never"}),
    ("describe_table", {"namespace": "mlb.lahman", "table_name": "batting"}),
    ("get_entity_features", {"entity": "mcp_gate_no_such_entity", "keys": {"id": 1}}),
    ("get_feature_view", {"name": "mcp_gate_no_such_view"}),
    ("get_training_dataset", {"dataset_id": "00000000-0000-0000-0000-000000000000"}),
    ("list_entities", {}),
    ("list_namespaces", {}),
    ("list_streams", {}),
    ("list_tables", {}),
    ("poll_events", {"stream": "events:catalog", "limit": 2}),
    ("publish_message", {"topic": "mcp.gate", "data": {"never": True}, "stream": NOPE}),
    ("query_event_log", {"limit": 1, "where": "event_type = 'mcp.gate.none'"}),
    ("query_sql", {"sql": "SELECT 1 AS x"}),
    ("query_sql_readonly", {"sql": "SELECT 1 AS x"}),
    ("read_group", {"stream": NOPE, "group": "nogroup"}),
    ("search_features", {"text": "batting"}),
    ("subscribe_webhook", {"streams": [NOPE], "webhook_url": "https://example.invalid/hook"}),
]


def post(url: str, key: str, body: dict, protocol: bool) -> dict | None:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {key}",
    }
    if protocol:
        headers["Mcp-Protocol-Version"] = PROTOCOL
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 (operator-supplied URL)
        raw = resp.read().decode()
        session = resp.headers.get("Mcp-Session-Id")
    if not raw.strip():
        return None
    if raw.lstrip().startswith("{"):
        msg = json.loads(raw)
    else:
        payloads = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        msg = json.loads(payloads[-1])
    if session:
        msg["_session"] = session
    return msg


def call(url: str, key: str, name: str, args: dict) -> dict:
    init = post(url, key, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "parity-probe", "version": "1"}}}, False)
    if init is None or "result" not in init:
        raise RuntimeError(f"initialize failed at {url}: {init}")
    post(url, key, {"jsonrpc": "2.0", "method": "notifications/initialized"}, True)
    res = post(url, key, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": name, "arguments": args}}, True)
    if res is None:
        raise RuntimeError(f"empty tools/call response from {url}")
    return res


# Upstream fields that differ between two calls to the SAME server (measured
# 2026-10-18: Python vs itself): timings, and /namespaces and /tables ordering.
VOLATILE_KEYS = {"execution_time_ms"}
UNORDERED_KEYS = {"namespaces", "tables"}


def normalize(structured: object) -> object:
    """Map Python's error shape to Go's (Python side only)."""
    if isinstance(structured, dict) and structured.get("error") is True and "status_code" in structured:
        return {"status_code": structured["status_code"], "detail": structured.get("detail")}
    return structured


def stable(value: object) -> object:
    """Drop volatile fields and order unordered lists, recursively."""
    if isinstance(value, dict):
        return {k: (sorted(v, key=json.dumps) if k in UNORDERED_KEYS and isinstance(v, list) else stable(v))
                for k, v in value.items() if k not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return value


def verdict(exact: bool, normalized: bool) -> str:
    return "same" if exact else ("same~" if normalized else "DIFF")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--a", required=True, help="reference endpoint (Python)")
    parser.add_argument("--b", required=True, help="candidate endpoint (Go)")
    args = parser.parse_args()
    key = os.environ.get("MCP_PROBE_KEY", "")
    if not key:
        print("MCP_PROBE_KEY is not set", file=sys.stderr)
        return 2
    mismatches = 0
    print(f"{'tool':22} {'status':>6}  text  structured  isError(A/B)")
    for name, tool_args in CALLS:
        try:
            a, b = call(args.a, key, name, tool_args), call(args.b, key, name, tool_args)
        except (urllib.error.URLError, RuntimeError) as exc:
            print(f"{name:22} ERROR {exc}")
            mismatches += 1
            continue
        if "error" in a or "error" in b:
            same = a.get("error", {}).get("code") == b.get("error", {}).get("code")
            print(f"{name:22} jsonrpc-error A={a.get('error')} B={b.get('error')}")
            mismatches += 0 if same else 1
            continue
        ra, rb = a["result"], b["result"]
        ta, tb = ra["content"][0]["text"], rb["content"][0]["text"]
        text = verdict(ta == tb, stable(json.loads(ta)) == stable(json.loads(tb)))
        sa, sb = normalize(ra.get("structuredContent")), rb.get("structuredContent")
        structured = verdict(sa == sb, stable(sa) == stable(sb))
        status = sb.get("status_code", 200) if isinstance(sb, dict) and "status_code" in sb and rb.get("isError") else 200
        print(f"{name:22} {status:>6}  {text:5} {structured:10}  {bool(ra.get('isError'))}/{bool(rb.get('isError'))}")
        if "DIFF" in (text, structured):
            mismatches += 1
            print("    A:", json.dumps(sa)[:300])
            print("    B:", json.dumps(sb)[:300])
    print(f"\n{len(CALLS)} tools, {mismatches} mismatches "
          f"(same~ = equal once {sorted(VOLATILE_KEYS)} are dropped and {sorted(UNORDERED_KEYS)} compared as sets)")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
