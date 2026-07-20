"""Model Gateway phase-1 exit gate (WS b03ff967).

Runs inside a provisioned JupyterLab container. Env vars set manually
(compute-service injection is phase 2):
  CATALYST_MODELS_URL  - http://catalyst-models.catalyst
  CATALYST_MODELS_KEY  - gateway key (LiteLLM master key until phase-2 mints
                         per-instance virtual keys)
"""
import os
import sys

BASE = os.environ["CATALYST_MODELS_URL"]
KEY = os.environ["CATALYST_MODELS_KEY"]
results = []


def check(name, fn):
    try:
        detail = fn()
        results.append((name, True, detail))
        print(f"PASS {name}: {detail}")
    except Exception as e:
        results.append((name, False, repr(e)))
        print(f"FAIL {name}: {e!r}")


def openai_completion():
    from openai import OpenAI
    client = OpenAI(base_url=f"{BASE}/v1", api_key=KEY)
    r = client.chat.completions.create(
        model="catalyst/fast",
        messages=[{"role": "user", "content": "Reply with exactly: openai-sdk-ok"}],
        max_tokens=100,
    )
    content = r.choices[0].message.content.strip()
    assert "openai-sdk-ok" in content, content
    return f"content={content!r} model={r.model} tokens={r.usage.total_tokens}"


def openai_streaming():
    from openai import OpenAI
    client = OpenAI(base_url=f"{BASE}/v1", api_key=KEY)
    stream = client.chat.completions.create(
        model="catalyst/fast",
        messages=[{"role": "user", "content": "Count from 1 to 5, digits only."}],
        # generous cap: gpt-oss spends tokens on its reasoning channel first
        max_tokens=600,
        stream=True,
    )
    events = 0
    text = ""
    for c in stream:
        events += 1
        if c.choices and c.choices[0].delta.content:
            text += c.choices[0].delta.content
    assert events > 1, f"expected multiple stream events, got {events}"
    assert "5" in text, f"no content in {events} events: {text!r}"
    return f"{events} stream events, text={text.strip()[:40]!r}"


def anthropic_messages():
    from anthropic import Anthropic
    client = Anthropic(base_url=BASE, api_key=KEY)
    r = client.messages.create(
        model="catalyst/code",
        max_tokens=300,
        messages=[{"role": "user", "content": "Reply with exactly: anthropic-sdk-ok"}],
    )
    texts = [b.text for b in r.content if getattr(b, "type", "") == "text"]
    assert any("anthropic-sdk-ok" in t for t in texts), r.content
    return f"type={r.type} stop={r.stop_reason} text={texts[-1].strip()!r} usage={r.usage.input_tokens}+{r.usage.output_tokens}"


check("openai-sdk-completion", openai_completion)
check("openai-sdk-streaming", openai_streaming)
check("anthropic-sdk-messages", anthropic_messages)

failed = [n for n, ok, _ in results if not ok]
print(f"\n{'ALL PASS' if not failed else 'FAILURES: ' + ', '.join(failed)}")
sys.exit(1 if failed else 0)
