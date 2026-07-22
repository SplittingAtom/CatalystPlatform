"""Reference Foundry Agent — a headless, invokable Catalyst data agent.

Implements the normative Foundry Agent Protocol (spec 1f94d8b3 D13):

    GET  /healthz        -> {"status": "ok"}
    POST /invoke {input, sql?}
                         -> {"output", "sql", "rows", "row_count",
                             "tokens_in", "tokens_out"}
    POST /chat  {messages:[{role,content}]}
                         -> {"message": {...}, "tokens_in", "tokens_out"}
    GET  /runs           -> [{id, kind, status, ...}]
    GET  /runs/{id}      -> {...}

This reference image IS the adapter (no sidecar). A custom harness may implement
the protocol directly instead. The agent answers questions about the Catalyst
lake using the injected credentials (CATALYST_API_URL / CATALYST_API_KEY) and,
when available, the model gateway (OPENAI_BASE_URL / OPENAI_API_KEY).
"""

import os
import time
import uuid

import httpx
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Foundry Reference Agent")

LAKE_URL = os.getenv("CATALYST_API_URL", "").rstrip("/")
LAKE_KEY = os.getenv("CATALYST_API_KEY", "")
MODEL_URL = os.getenv("OPENAI_BASE_URL", "").rstrip("/")
MODEL_KEY = os.getenv("OPENAI_API_KEY", "")
MODEL = os.getenv("FOUNDRY_AGENT_MODEL", "catalyst/fast")

# Local run log — the PLATFORM is the durable record (agent_runs); this is a
# best-effort in-process view exposed via the protocol.
_RUNS: list[dict] = []


def _query_lake(sql: str) -> dict:
    r = httpx.post(f"{LAKE_URL}/query/sql", timeout=30,
                   headers={"X-API-Key": LAKE_KEY, "Content-Type": "application/json"},
                   json={"sql": sql})
    r.raise_for_status()
    return r.json()


def _ask_model(prompt: str) -> tuple[str, int, int]:
    if not (MODEL_URL and MODEL_KEY):
        return "", 0, 0
    r = httpx.post(f"{MODEL_URL}/chat/completions", timeout=60,
                   headers={"Authorization": f"Bearer {MODEL_KEY}"},
                   json={"model": MODEL, "max_tokens": 400,
                         "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    d = r.json()
    usage = d.get("usage", {})
    return (d["choices"][0]["message"]["content"],
            int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))


@app.get("/healthz")
def healthz():
    return {"status": "ok", "agent": "foundry-reference",
            "lake": bool(LAKE_KEY), "model": bool(MODEL_KEY)}


class InvokeIn(BaseModel):
    input: str = ""
    sql: str | None = None


@app.post("/invoke")
def invoke(body: InvokeIn):
    run = {"id": str(uuid.uuid4()), "kind": "invoke", "status": "running",
           "started_at": time.time(), "tokens_in": 0, "tokens_out": 0}
    _RUNS.insert(0, run)
    try:
        sql = (body.sql or "").strip()
        # Treat a raw SELECT/WITH input as SQL; otherwise use the default insight.
        if not sql and body.input.strip().lower().startswith(("select", "with")):
            sql = body.input.strip()
        if not sql:
            sql = ("SELECT player_id, SUM(hr) AS career_hr FROM mlb.lahman.batting "
                   "GROUP BY player_id ORDER BY career_hr DESC LIMIT 5")
        q = _query_lake(sql)
        rows, cols = q.get("data", {}), [c["name"] for c in q.get("schema", [])]
        n = q.get("row_count", 0)
        summary = ""
        ti = to = 0
        if body.input.strip():
            prompt = (f"You are a Catalyst data agent. The user asked: "
                      f"{body.input!r}. A query returned {n} rows with columns "
                      f"{cols} and data {rows}. Answer in one or two sentences.")
            summary, ti, to = _ask_model(prompt)
        run.update(status="completed", tokens_in=ti, tokens_out=to,
                   finished_at=time.time())
        return {"output": summary or f"{n} rows from the lake.",
                "sql": sql, "columns": cols, "rows": rows, "row_count": n,
                "tokens_in": ti, "tokens_out": to, "run_id": run["id"]}
    except Exception as e:
        run.update(status="failed", error=str(e), finished_at=time.time())
        return {"output": f"agent error: {e}", "row_count": 0,
                "tokens_in": 0, "tokens_out": 0, "run_id": run["id"]}


class ChatIn(BaseModel):
    messages: list[dict]


@app.post("/chat")
def chat(body: ChatIn):
    run = {"id": str(uuid.uuid4()), "kind": "chat", "status": "running",
           "started_at": time.time()}
    _RUNS.insert(0, run)
    prompt = "\n".join(f"{m.get('role')}: {m.get('content')}" for m in body.messages)
    try:
        text, ti, to = _ask_model(prompt or "Say hello from the Catalyst agent.")
        run.update(status="completed", tokens_in=ti, tokens_out=to, finished_at=time.time())
        return {"message": {"role": "assistant", "content": text or "(no model configured)"},
                "tokens_in": ti, "tokens_out": to, "run_id": run["id"]}
    except Exception as e:
        run.update(status="failed", error=str(e), finished_at=time.time())
        return {"message": {"role": "assistant", "content": f"agent error: {e}"},
                "tokens_in": 0, "tokens_out": 0, "run_id": run["id"]}


@app.get("/runs")
def runs():
    return _RUNS[:50]


@app.get("/runs/{run_id}")
def run_one(run_id: str):
    return next((r for r in _RUNS if r["id"] == run_id), {"error": "not found"})
