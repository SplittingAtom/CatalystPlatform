"""A token pasted into an address never reaches the access log (CAT-361, spec ac-9)."""

import io
import logging

import pytest

from core.oauth import log_scrub, tokens


@pytest.mark.parametrize("kind", [tokens.ACCESS, tokens.REFRESH, tokens.INTERNAL, tokens.CODE])
def test_the_access_log_line_keeps_the_prefix_and_loses_the_secret(kind):
    token = tokens.generate(kind)
    logger = logging.getLogger("uvicorn.access")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger.addHandler(handler)
    previous, logger.level = logger.level, logging.INFO
    try:
        log_scrub.install()
        log_scrub.install()                                                       # twice is once
        assert sum(isinstance(f, log_scrub.TokenScrubFilter) for f in logger.filters) == 1
        # uvicorn's own call: the request line is the third argument.
        logger.info('%s - "%s %s HTTP/%s" %d', "10.0.0.1:1", "DELETE", f"/oauth/connections/{token}?x={token}", "1.1", 404)
        logger.info("GET /mcp?access_token=" + token)
    finally:
        logger.removeHandler(handler)
        logger.level = previous
    written = stream.getvalue()
    secret = token[len(tokens.PREFIXES[kind]):]
    assert secret not in written and secret[:8] not in written
    assert written.count(tokens.PREFIXES[kind] + "[masked]") == 3
    assert '"DELETE /oauth/connections/' in written and "404" in written


def test_other_lines_are_left_alone():
    assert log_scrub.scrub('GET /catalog/tables?name=cmcp HTTP/1.1') == 'GET /catalog/tables?name=cmcp HTTP/1.1'
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4:5", "GET", "/health", "1.1", 200), None)
    assert log_scrub.TokenScrubFilter().filter(record) is True
    assert record.args == ("1.2.3.4:5", "GET", "/health", "1.1", 200)
