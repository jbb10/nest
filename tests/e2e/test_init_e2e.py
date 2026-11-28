"""E2E tests for the init command.

Tests run actual CLI commands via subprocess in temp directories.
"""

import json

import pytest

from .conftest import run_cli


@pytest.mark.e2e
class TestInitE2E:
    """E2E tests for nest init command."""

    def test_init_into_a_target_directory_then_refuses_a_second_init(self, fresh_temp_dir):
        """`--dir` initializes only the target, and a second init leaves it untouched."""
        cwd = fresh_temp_dir / "cwd"
        target = fresh_temp_dir / "project"
        cwd.mkdir()
        target.mkdir()

        first = run_cli(["init", "--dir", str(target)], cwd=cwd)

        assert first.exit_code == 0, first.stderr
        assert "initialized" in first.stdout.lower()
        assert list(cwd.iterdir()) == []
        assert list((target / "_nest_sources").iterdir()) == []
        assert list((target / "_nest_context").iterdir()) == []
        manifest = target / ".nest" / "manifest.json"
        assert {"nest_version", "files"} <= json.loads(manifest.read_text("utf-8")).keys()
        for git_file in (".gitignore", ".gitattributes"):
            assert b"\r" not in (target / git_file).read_bytes()
        agent_file = target / ".github" / "agents" / "nest.agent.md"
        assert agent_file.is_file()
        before = {p: p.read_bytes() for p in (manifest, agent_file)}

        second = run_cli(["init", "--dir", str(target)], cwd=cwd)

        assert second.exit_code == 1, second.stdout + second.stderr
        assert "already" in (second.stdout + second.stderr).lower()
        assert {p: p.read_bytes() for p in before} == before
