#!/usr/bin/env python3
"""foundry_probe.py - stdlib-only protocol probe for the foundry-mcp server.

Run INSIDE the api pod (python 3.12, script on stdin; probe args are positional after `-`):
    kubectl exec -i -n catalyst deploy/api -- python3 - [FLAGS] SUBCOMMAND ... < foundry_probe.py
(or scripts/mcp/foundry-probe.sh).  Global flags go BEFORE the subcommand.

Config (flag overrides env): --url/FOUNDRY_MCP_URL (default in-cluster FQDN), --api-url/API_URL
(login only, default http://api:8000), --login-email/FOUNDRY_LOGIN_EMAIL, --login-password/
FOUNDRY_LOGIN_PASSWORD, --api-key/FOUNDRY_API_KEY (X-API-Key, wins over login), --timeout,
--protocol 2025-11-25 (default; initialize, echoes Mcp-Session-Id if issued) | 2026-07-28
(stateless: Mcp-Method header + _meta version/capabilities per request, no initialize),
--selftest (pure-function tests, no network).

Subcommands:  tools [--json] | call TOOL ['{json}'] [--allow-error] |
  assert-redacted TOOL ['{json}'] [--ignore-key K ...] | expect-error TOOL ['{json}'] --status N |
  suite PATH|env:VAR [--verbose]

Suite step schema (JSON list of objects):
  {"name": str, "cmd": "call|assert-redacted|expect-error", "tool": str, "args": {...},
   "status": 403 (expect-error), "allow_error": false (call), "ignore_keys": ["tokens_used"]
   (assert-redacted; exact key, case-insensitive),
   "expect": {"structured_path": "runtimes", "min_count": 0, "max_count": 9}}
  `expect` applies to call/assert-redacted; structured_path is dotted ("items.0.name").

Redaction denylist, KEY names (case-insensitive, any depth): injected_env, injected, ssh*, *token*,
*secret*, *credential*, password, *api_key*, *access_key*, authorization, cookie, open_url; string
VALUES matching ^(sk|pk)_live_, ^Bearer , ^eyJ.  KNOWN OVER-MATCH: usage metrics such as
`tokens_used` match *token*; the denylist stays strict, steps opt out via "ignore_keys".

Exit: 0 ok | 1 check failed / tool isError | 2 redaction leak | 3 usage/transport/protocol error
(no traceback).  Credentials in env/argv are visible in `ps`/shell history: use throwaway keys.
"""
from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any

DEFAULT_URL = "http://foundry-mcp.catalyst.svc.cluster.local:8820/mcp"
STATELESS = frozenset({"2026-07-28"})
META_VER, META_CAPS = "io.modelcontextprotocol/protocolVersion", "io.modelcontextprotocol/clientCapabilities"
KEY_DENYLIST = ("injected_env", "injected", "ssh*", "*token*", "*secret*", "*credential*", "password",
                "*api_key*", "*access_key*", "authorization", "cookie", "open_url")
KEY_RE = re.compile("|".join(fnmatch.translate(p) for p in KEY_DENYLIST), re.I)
VALUE_RE = re.compile(r"^(sk|pk)_live_|^Bearer |^eyJ")
EXCERPT = 400


class ProbeError(Exception):
    """Expected failure (usage, transport, protocol): reported without a traceback."""


@dataclass(frozen=True)
class Config:
    url: str
    protocol: str
    auth: dict
    timeout: float
    session_id: str | None = None


@dataclass(frozen=True)
class Outcome:
    is_error: bool
    text: str
    structured: Any


def parse_sse(text: str) -> list:
    """SSE body or plain JSON (object or batch) -> list of JSON-RPC messages."""
    s = text.strip()
    if s[:1] in ("{", "["):
        try:
            parsed = json.loads(s)
            return parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            pass
    messages, data = [], []
    for line in text.splitlines() + [""]:
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif line == "" and data:
            try:
                messages.append(json.loads("\n".join(data)))
            except json.JSONDecodeError:
                pass
            data = []
    return messages


def pick_response(messages: list, req_id: str) -> dict:
    dicts = [m for m in messages if isinstance(m, dict)]
    chosen = [m for m in dicts if m.get("id") == req_id] or [m for m in dicts if "result" in m or "error" in m]
    if not chosen:
        raise ProbeError(f"no JSON-RPC response in body ({len(messages)} message(s))")
    return chosen[-1]


def find_leaks(obj: Any, ignore_keys=(), path: str = "$") -> list:
    """Paths of denylisted keys / secret-looking string values (see module docstring)."""
    ignore = {k.lower() for k in ignore_keys}
    if isinstance(obj, dict):
        return [p for k, v in obj.items()
                for p in ([f"{path}.{k}"] if KEY_RE.fullmatch(str(k)) and str(k).lower() not in ignore else [])
                + find_leaks(v, ignore_keys, f"{path}.{k}")]
    if isinstance(obj, list):
        return [p for i, v in enumerate(obj) for p in find_leaks(v, ignore_keys, f"{path}[{i}]")]
    return [path] if isinstance(obj, str) and VALUE_RE.match(obj) else []


def scan_text_block(text: str, ignore_keys=(), path: str = "$text") -> list:
    try:
        return find_leaks(json.loads(text), ignore_keys, path)
    except json.JSONDecodeError:
        words = (w.strip("\"'`,;()[]{}") for w in text.split())
        return [f"{path}:{w[:10]}..." for w in words if VALUE_RE.match(w)]


def get_path(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        elif isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            raise KeyError(dotted)
    return obj


def check_expect(structured: Any, expect: dict | None) -> list:
    """Failure strings for an `expect` block (empty list = ok)."""
    if not expect:
        return []
    path = expect.get("structured_path", "")
    try:
        value = get_path(structured, path) if path else structured
        count = len(value)
    except KeyError:
        return [f"structured_path '{path}' not found"]
    except TypeError:
        return [f"'{path}' has no length"]
    lo, hi = expect.get("min_count"), expect.get("max_count")
    return ([f"{path}: count {count} < min_count {lo}"] if lo is not None and count < lo else []) + \
           ([f"{path}: count {count} > max_count {hi}"] if hi is not None and count > hi else [])


def status_mentioned(out: Outcome, status: int) -> bool:
    blob = out.text + json.dumps(out.structured, default=str)
    return re.search(rf"(?<!\d){status}(?!\d)", blob) is not None


def build_headers(cfg: Config, method: str) -> dict:
    return {"MCP-Protocol-Version": cfg.protocol, "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json", **cfg.auth,
            **({"Mcp-Session-Id": cfg.session_id} if cfg.session_id else {}),
            **({"Mcp-Method": method} if cfg.protocol in STATELESS else {})}


def with_meta(cfg: Config, params: dict) -> dict:
    if cfg.protocol not in STATELESS:
        return params
    return {**params, "_meta": {**params.get("_meta", {}), META_VER: cfg.protocol, META_CAPS: {}}}


def http_post(url: str, headers: dict, body: dict, timeout: float):
    req = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {k.lower(): v for k, v in resp.getheaders()}, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise ProbeError(f"HTTP {exc.code} from {url}: {exc.read().decode('utf-8', 'replace')[:EXCERPT]!r}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ProbeError(f"transport error talking to {url}: {exc}") from None


def login(api_url: str, email: str, password: str, timeout: float) -> str:
    _, text = http_post(f"{api_url.rstrip('/')}/auth/login", {"Content-Type": "application/json"},
                        {"email": email, "password": password}, timeout)
    try:
        return json.loads(text)["access_token"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ProbeError(f"login response had no access_token: {text[:EXCERPT]!r}") from None


def rpc(cfg: Config, method: str, params: dict, notify: bool = False):
    """One JSON-RPC message. Returns (response message | None, response headers)."""
    req_id = uuid.uuid4().hex[:12]
    body = {"jsonrpc": "2.0", "method": method, "params": with_meta(cfg, params), **({} if notify else {"id": req_id})}
    hdrs, text = http_post(cfg.url, build_headers(cfg, method), body, cfg.timeout)
    return (None if notify else pick_response(parse_sse(text), req_id)), hdrs


def open_session(cfg: Config) -> Config:
    """Handshake (stateful protocols only); returns a new Config carrying any session id."""
    if cfg.protocol in STATELESS:
        return cfg
    init = {"protocolVersion": cfg.protocol, "capabilities": {}, "clientInfo": {"name": "foundry-probe", "version": "1"}}
    msg, hdrs = rpc(cfg, "initialize", init)
    if "error" in msg:
        raise ProbeError(f"initialize failed: {json.dumps(msg['error'])[:EXCERPT]}")
    sess = dataclasses.replace(cfg, session_id=hdrs.get("mcp-session-id"))
    rpc(sess, "notifications/initialized", {}, notify=True)
    return sess


def list_tools(cfg: Config) -> list:
    tools, cursor = [], None
    for _ in range(50):
        msg, _ = rpc(cfg, "tools/list", {"cursor": cursor} if cursor else {})
        if "error" in msg:
            raise ProbeError(f"tools/list failed: {json.dumps(msg['error'])[:EXCERPT]}")
        tools, cursor = tools + list(msg["result"].get("tools", [])), msg["result"].get("nextCursor")
        if not cursor:
            break
    return tools


def call_tool(cfg: Config, name: str, args: dict) -> Outcome:
    msg, _ = rpc(cfg, "tools/call", {"name": name, "arguments": args})
    if "error" in msg:
        return Outcome(True, json.dumps(msg["error"]), None)
    res = msg.get("result", {})
    texts = [b.get("text", "") for b in res.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
    return Outcome(bool(res.get("isError")), "\n".join(texts), res.get("structuredContent"))


def describe(out: Outcome) -> list:
    return [f"status: {'error' if out.is_error else 'ok'}", f"isError: {out.is_error}", "text:", out.text or "(none)"] + \
           (["structuredContent:", json.dumps(out.structured, indent=2, sort_keys=True, default=str)]
            if out.structured is not None else [])


def check_call(cfg: Config, tool: str, args: dict, allow_error=False, expect=None):
    out = call_tool(cfg, tool, args)
    fails = check_expect(out.structured, expect)
    return (1 if (out.is_error and not allow_error) or fails else 0), describe(out) + [f"EXPECT FAIL: {f}" for f in fails]


def check_redacted(cfg: Config, tool: str, args: dict, ignore_keys=(), expect=None):
    out = call_tool(cfg, tool, args)
    if out.is_error:
        return 1, ["tool returned isError; cannot assert redaction"] + describe(out)
    leaks = (find_leaks(out.structured, ignore_keys, "$structured") if out.structured is not None else []) \
        + scan_text_block(out.text, ignore_keys)
    if leaks:
        return 2, [f"LEAK at {p}" for p in leaks]
    fails = check_expect(out.structured, expect)
    return (1 if fails else 0), ["no denylisted keys or secret-looking values"] + [f"EXPECT FAIL: {f}" for f in fails]


def check_error(cfg: Config, tool: str, args: dict, status: int, contains: str = ""):
    """An isError result that mentions `status` (a number) or, when `contains` is given, that text
    (the SDK reports schema violations as isError text without a code)."""
    out = call_tool(cfg, tool, args)
    if not out.is_error:
        return 1, [f"expected an error mentioning {contains or status}, got success"] + describe(out)
    if contains:
        if contains not in out.text:
            return 1, [f"error did not contain {contains!r}"] + describe(out)
        return 0, [f"got expected error containing {contains!r}:"] + describe(out)
    if not status_mentioned(out, status):
        return 1, [f"error did not mention status {status}"] + describe(out)
    return 0, [f"got expected error ({status}):"] + describe(out)


def run_step(cfg: Config, step: dict):
    cmd, tool, args, expect = step.get("cmd"), step.get("tool"), step.get("args", {}), step.get("expect")
    if cmd not in ("call", "assert-redacted", "expect-error") or not tool or not isinstance(args, dict):
        return 1, ["invalid step: need cmd in call|assert-redacted|expect-error, tool, args object"]
    try:
        if cmd == "call":
            return check_call(cfg, tool, args, bool(step.get("allow_error")), expect)
        if cmd == "assert-redacted":
            return check_redacted(cfg, tool, args, step.get("ignore_keys", ()), expect)
        return check_error(cfg, tool, args, int(step.get("status", 0)), str(step.get("contains", "")))
    except (ProbeError, ValueError) as exc:
        return 3, [str(exc)]


def load_steps(spec: str) -> list:
    try:
        raw = os.environ[spec[4:]] if spec.startswith("env:") else open(spec, encoding="utf-8").read()
        steps = json.loads(raw)
    except (KeyError, OSError, json.JSONDecodeError) as exc:
        raise ProbeError(f"cannot load suite {spec!r}: {exc!r}") from None
    if not isinstance(steps, list):
        raise ProbeError("suite JSON must be a list of steps")
    return steps


def run_suite(cfg: Config, steps: list, verbose: bool) -> int:
    results = []
    for i, step in enumerate(steps, 1):
        name = step.get("name", f"step-{i}") if isinstance(step, dict) else f"step-{i}"
        code, lines = run_step(cfg, step) if isinstance(step, dict) else (1, ["step is not an object"])
        results = results + [(name, code)]
        print(f"{'PASS' if code == 0 else 'FAIL'}  {name}")
        if code != 0 or verbose:
            print("\n".join("      " + ln for blk in lines for ln in str(blk).splitlines()))
    failed = [n for n, c in results if c != 0]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return max([c for _, c in results] + [0])


class Parser(argparse.ArgumentParser):
    def error(self, message):  # exit 3, because 2 means "redaction leak"
        self.print_usage(sys.stderr)
        print(f"foundry_probe: usage error: {message}", file=sys.stderr)
        sys.exit(3)


def build_parser() -> argparse.ArgumentParser:
    env = os.environ.get
    p = Parser(prog="foundry_probe", description="Probe the foundry-mcp server")
    for flag, var, default in (("url", "FOUNDRY_MCP_URL", DEFAULT_URL), ("api-url", "API_URL", "http://api:8000"),
                               ("login-email", "FOUNDRY_LOGIN_EMAIL", None),
                               ("login-password", "FOUNDRY_LOGIN_PASSWORD", None), ("api-key", "FOUNDRY_API_KEY", None)):
        p.add_argument(f"--{flag}", default=env(var) or default)
    p.add_argument("--protocol", default="2025-11-25", choices=["2025-11-25", "2026-07-28"])
    p.add_argument("--timeout", type=float, default=60.0)
    p.add_argument("--selftest", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("tools").add_argument("--json", action="store_true")
    for name in ("call", "assert-redacted", "expect-error"):
        sp = sub.add_parser(name)
        sp.add_argument("tool")
        sp.add_argument("args", nargs="?", default="{}")
        {"call": lambda: sp.add_argument("--allow-error", action="store_true"),
         "assert-redacted": lambda: sp.add_argument("--ignore-key", action="append", default=[]),
         "expect-error": lambda: sp.add_argument("--status", type=int, required=True)}[name]()
    sp = sub.add_parser("suite")
    sp.add_argument("path")
    sp.add_argument("--verbose", action="store_true")
    return p


def make_config(a: argparse.Namespace) -> Config:
    if a.api_key:
        auth = {"X-API-Key": a.api_key}
    elif a.login_email and a.login_password:
        auth = {"Authorization": f"Bearer {login(a.api_url, a.login_email, a.login_password, a.timeout)}"}
    else:
        raise ProbeError("no credential: pass --api-key or --login-email/--login-password (or FOUNDRY_* env)")
    return Config(a.url, a.protocol, auth, a.timeout)


def parse_args_json(raw: str) -> dict:
    try:
        val = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"tool arguments are not valid JSON: {exc}") from None
    if not isinstance(val, dict):
        raise ProbeError("tool arguments must be a JSON object")
    return val


def cmd_tools(cfg: Config, as_json: bool) -> int:
    tools = list_tools(cfg)
    if as_json:
        print(json.dumps(tools, indent=2, sort_keys=True))
        return 0
    ann = lambda t, k: str(t.get("annotations", {}).get(k, "-"))  # noqa: E731
    w = max([len(t.get("name", "?")) for t in tools] + [4])
    print(f"{'TOOL'.ljust(w)}  READONLY  DESTRUCTIVE")
    print("\n".join(f"{t.get('name', '?').ljust(w)}  {ann(t, 'readOnlyHint').ljust(8)}  {ann(t, 'destructiveHint')}" for t in tools))
    print(f"\n{len(tools)} tool(s)")
    return 0


def dispatch(cfg: Config, a) -> int:
    if a.cmd == "tools":
        return cmd_tools(cfg, a.json)
    if a.cmd == "suite":
        return run_suite(cfg, load_steps(a.path), a.verbose)
    args = parse_args_json(a.args)
    code, lines = {"call": lambda: check_call(cfg, a.tool, args, a.allow_error),
                   "assert-redacted": lambda: check_redacted(cfg, a.tool, args, a.ignore_key),
                   "expect-error": lambda: check_error(cfg, a.tool, args, a.status)}[a.cmd]()
    print("\n".join(lines))
    return code


def selftest() -> int:
    sse = 'event: message\ndata: {"id":"a","result":{"x":1}}\n\nevent: message\ndata: {"id":\ndata: "b"}\n\n'
    msgs = parse_sse(sse)
    deny = ("injected_env", "injected", "ssh_host", "client_secret", "db_credentials", "password", "api_key_id",
            "aws_access_key", "authorization", "cookie", "open_url")
    st, sf = Config("", "2026-07-28", {}, 1), Config("", "2025-11-25", {}, 1)
    checks = {
        "sse multi-event + multi-line data": len(msgs) == 2 and msgs[1] == {"id": "b"},
        "json object/batch, empty, garbage": parse_sse('{"id":2}') == [{"id": 2}] and parse_sse('[{"id":1}]') == [{"id": 1}]
        and parse_sse("") == [] and parse_sse("garbage") == [],
        "pick by id": pick_response(msgs, "b") == {"id": "b"},
        "id/name/project_ref/description/key not flagged":
        find_leaks({"id": 1, "name": "n", "project_ref": "p", "description": "d", "key": "k"}) == [],
        "tokens_used flagged (known over-match)": find_leaks({"tokens_used": 5}) == ["$.tokens_used"],
        "ignore_keys opt-out, case-insensitive": find_leaks({"tokens_used": 5}, ["TOKENS_USED"]) == [],
        "nested path + list index": find_leaks({"a": [{"Password": "x"}]}) == ["$.a[0].Password"],
        "all 11 denylist keys flagged": len(find_leaks({k: 1 for k in deny})) == 11,
        "value patterns": find_leaks(["sk_live_a", "pk_live_b", "Bearer x", "eyJhbGci", "task_live_x", "bearer-ish"])
        == ["$[0]", "$[1]", "$[2]", "$[3]"],
        "text blocks (json + plain)": scan_text_block('{"a": {"token": "t"}}') == ["$text.a.token"]
        and scan_text_block("see Bearer abc") == [] and len(scan_text_block("use pk_live_zzzzzzzz now")) == 1,
        "get_path": get_path({"a": [{"b": 2}]}, "a.0.b") == 2,
        "expect min ok / min+max fail / missing path": check_expect({"r": []}, {"structured_path": "r", "min_count": 0}) == []
        and len(check_expect({"r": [1]}, {"structured_path": "r", "min_count": 2, "max_count": 0})) == 2
        and check_expect({}, {"structured_path": "zz"}) == ["structured_path 'zz' not found"],
        "status match is digit-bounded": status_mentioned(Outcome(True, '{"status":403}', None), 403)
        and not status_mentioned(Outcome(True, "port 14031", None), 403),
        "stateless _meta + Mcp-Method": with_meta(st, {"a": 1})["_meta"][META_CAPS] == {}
        and build_headers(st, "tools/list")["Mcp-Method"] == "tools/list",
        "stateful params/headers untouched": with_meta(sf, {"a": 1}) == {"a": 1} and "Mcp-Method" not in build_headers(sf, "x"),
    }
    for label, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {label}")
    bad = [k for k, ok in checks.items() if not ok]
    print(f"selftest: {'PASS' if not bad else str(len(bad)) + ' FAILURE(S)'} ({len(checks)} checks)")
    return 1 if bad else 0


def main(argv=None) -> int:
    parser = build_parser()
    a = parser.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        parser.error("a subcommand is required (tools|call|assert-redacted|expect-error|suite)")
    try:
        return dispatch(open_session(make_config(a)), a)
    except ProbeError as exc:
        print(f"PROBE ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
