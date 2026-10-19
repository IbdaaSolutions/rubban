"""Everything under tests/host runs real claude/tmux on the maintainer's machine.

It is marked ``host`` automatically so the default run (``-m 'not host'``) excludes it.
"""

import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/host/" in str(item.path):
            item.add_marker(pytest.mark.host)
