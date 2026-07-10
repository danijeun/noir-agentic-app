"""Autouse egress guard: every test in the suite runs inside the socket
allowlist. Brave is only allowed for tests marked @pytest.mark.allow_brave."""
from __future__ import annotations

import pytest

from noir_agentic_demo import egress
from noir_agentic_demo.router_cfg.config import RouterConfig


def pytest_configure(config):
    config.addinivalue_line("markers", "allow_brave: allow Brave search egress")


@pytest.fixture(autouse=True)
def egress_guard(request):
    allowed = {RouterConfig().router_host}
    if request.node.get_closest_marker("allow_brave"):
        allowed.add(egress.BRAVE_HOST)
    with egress.guard(allowed):
        yield
