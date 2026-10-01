"""Agent one-shot invocations outlive the 30 s default request timeout (cold wake + a full turn)."""

from api.middleware.timeout import TimeoutMiddleware


def test_invoke_paths_get_the_long_agent_timeout(monkeypatch):
    monkeypatch.setenv("AGENTS_INVOKE_TIMEOUT", "900")
    mw = TimeoutMiddleware(app=None)
    assert mw.get_timeout_for_path("/agents/definitions/5e8724f1-7cd2-4d48-848c-412443888b1b/invoke") == 900.0
    assert mw.get_timeout_for_path("/agents/1fffbe71-39c8-45e8-9b48-c1d274ad27be/invoke") == 900.0
    assert mw.get_timeout_for_path("/agents/x/sessions") == mw.default_timeout
