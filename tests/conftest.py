"""Shared pytest configuration for the Loewe OSD test suite."""

from __future__ import annotations

import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Allow the protocol simulator to use its loopback TCP server."""
    for item in items:
        if item.path.name == "test_protocol.py":
            item.add_marker(pytest.mark.usefixtures("socket_enabled"))
