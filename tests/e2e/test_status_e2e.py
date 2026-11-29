"""E2E test for the status command outside a project.

Pending and up-to-date reporting around a real sync is asserted in test_sync_e2e.py.
"""

from pathlib import Path

import pytest

from .conftest import run_cli


@pytest.mark.e2e
class TestStatusE2E:
    def test_status_outside_project_fails(self, fresh_temp_dir: Path) -> None:
        result = run_cli(["status"], cwd=fresh_temp_dir)

        assert result.exit_code == 1
        assert "No Nest project found" in result.stdout
        assert "nest init" in result.stdout
