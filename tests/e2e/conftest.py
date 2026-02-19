"""E2E test fixtures.

E2E tests require live services (API, UI) and a browser (Playwright).
They are excluded from the default pytest run via --ignore=tests/e2e
in pyproject.toml. Run them explicitly:

    pytest tests/e2e/ -v

Playwright's sync_api creates its own event loop internally via greenlet,
which contaminates the asyncio state for any subsequent pytest-asyncio
tests in the same process. This is why e2e tests must be isolated.
"""

import pytest


def pytest_collection_modifyitems(items):
    """Mark all e2e tests with the 'e2e' marker."""
    for item in items:
        if "e2e" in str(item.fspath):
            item.add_marker(pytest.mark.e2e)
