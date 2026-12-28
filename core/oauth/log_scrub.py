"""Keeps MCP sign-in tokens out of the HTTP access log.

No flow of the product puts a token in an address: tokens travel in headers and
form bodies, which the access log never shows. A caller can still paste one
into a path or query by mistake (``GET /oauth/connections/<token>``), and the
access log would then record the request line as it came. Every token of the
family has a recognisable prefix, so the request line is masked before it is
written: the prefix stays (which kind of token it was), the rest never does.
"""

from __future__ import annotations

import logging
import re

from core.oauth.tokens import FAMILY_PREFIX

# The prefix, a two-letter kind and then the secret part, in any spelling a URL may carry it.
_TOKEN = re.compile(re.escape(FAMILY_PREFIX) + r"([a-z]{2})_[A-Za-z0-9_\-%.~]+")
ACCESS_LOGGERS = ("uvicorn.access",)


def scrub(text: str) -> str:
    return _TOKEN.sub(lambda m: f"{FAMILY_PREFIX}{m.group(1)}_[masked]", text)


class TokenScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and FAMILY_PREFIX in record.msg:
            record.msg = scrub(record.msg)
        if isinstance(record.args, tuple) and any(isinstance(a, str) and FAMILY_PREFIX in a for a in record.args):
            record.args = tuple(scrub(a) if isinstance(a, str) else a for a in record.args)
        return True


def install() -> None:
    """Idempotent. Called where each HTTP service builds its app, so every worker process has it."""
    for name in ACCESS_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, TokenScrubFilter) for f in logger.filters):
            logger.addFilter(TokenScrubFilter())
