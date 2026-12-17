import pytest


@pytest.fixture(autouse=True)
def _no_real_input():
    """Overrides the root conftest guard: manual tests are the one place real input is allowed.

    They are still skipped unless DESKTOP_AGENT_MANUAL_TESTS=1 (see test_real_desktop.py).
    """
    yield
