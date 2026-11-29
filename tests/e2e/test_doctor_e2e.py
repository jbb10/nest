"""E2E tests for nest doctor command.

Every run_cli call passes timeout=30, deliberately below the 300s suite
default: doctor loads no Docling models and makes no LLM calls, so 30s is
ample headroom while still failing fast if the command hangs.
"""

import json
import shutil
from pathlib import Path

import pytest

from .conftest import run_cli, skip_without_docling

# Environment of a user who ran `nest config ai` before the AI-to-LLM rename.
_STALE_NEST_AI_ENV = {
    "NEST_LLM_API_KEY": "",
    "NEST_API_KEY": "",
    "OPENAI_API_KEY": "",
    "AZURE_OPENAI_API_KEY": "",
    "NEST_AI_API_KEY": "sk-stale",
    "NEST_AI_ENDPOINT": "https://example.invalid/v1",
    "NEST_AI_MODEL": "old-model",
}


@pytest.mark.e2e
class TestDoctorE2E:
    """E2E tests for nest doctor command."""

    def test_doctor_outside_a_project_reports_environment_only(self, fresh_temp_dir: Path) -> None:
        result = run_cli(["doctor"], cwd=fresh_temp_dir, timeout=30)

        assert result.exit_code == 0
        for label in ("Environment", "Python:", "uv:", "Nest:"):
            assert label in result.stdout
        assert "Manifest:" not in result.stdout
        assert "Run in a Nest project for full diagnostics" in result.stdout

    def test_doctor_flags_stale_nest_ai_variables(self, fresh_temp_dir: Path) -> None:
        """An upgraded shell still exporting NEST_AI_* gets a specific pointer."""
        result = run_cli(["doctor"], cwd=fresh_temp_dir, timeout=30, env=_STALE_NEST_AI_ENV)

        assert result.exit_code == 0
        assert "LLM: not configured" in result.stdout
        assert "NEST_AI_API_KEY" in result.stdout
        assert "nest config llm" in result.stdout

    @skip_without_docling
    def test_doctor_reports_the_real_model_cache(self, fresh_temp_dir: Path) -> None:
        result = run_cli(["doctor"], cwd=fresh_temp_dir, timeout=30)

        assert result.exit_code == 0
        assert "ML Models" in result.stdout
        assert "Cache path:" in result.stdout
        assert "docling" in result.stdout.lower()

    def test_doctor_on_a_healthy_project_needs_no_repairs(self, initialized_project: Path) -> None:
        before = _snapshot(initialized_project)

        plain = run_cli(["doctor"], cwd=initialized_project, timeout=30)
        fix = run_cli(["doctor", "--fix"], cwd=initialized_project, timeout=30)

        assert plain.exit_code == 0
        for label in ("Project", "Manifest:", "Agent files:", "Folders:"):
            assert label in plain.stdout
        assert "All systems operational" in plain.stdout
        assert fix.exit_code == 0
        assert "No repairs needed" in fix.stdout
        assert _snapshot(initialized_project) == before

    def test_doctor_diagnoses_then_repairs_a_missing_manifest_and_agent(
        self, initialized_project: Path
    ) -> None:
        manifest_path = initialized_project / ".nest" / "manifest.json"
        agent_file = initialized_project / ".github" / "agents" / "nest.agent.md"
        manifest_path.unlink()
        agent_file.unlink()

        diagnosis = run_cli(["doctor"], cwd=initialized_project, timeout=30)

        assert diagnosis.exit_code == 0
        assert "Manifest missing" in diagnosis.stdout
        assert "Agent files missing" in diagnosis.stdout
        assert "nest doctor --fix" in diagnosis.stdout
        assert not manifest_path.exists()
        assert not agent_file.exists()

        repair = run_cli(["doctor", "--fix"], cwd=initialized_project, timeout=30)

        assert repair.exit_code == 0, repair.stdout
        assert agent_file.read_text(encoding="utf-8").startswith("---\n")
        assert {"nest_version", "files"} <= json.loads(manifest_path.read_text("utf-8")).keys()
        after = run_cli(["doctor"], cwd=initialized_project, timeout=30)
        assert "All systems operational" in after.stdout

    def test_doctor_fix_rebuilds_a_corrupt_manifest_and_missing_folders(
        self, initialized_project: Path
    ) -> None:
        manifest_path = initialized_project / ".nest" / "manifest.json"
        manifest_path.write_text("{invalid json}")
        shutil.rmtree(initialized_project / "_nest_sources")
        shutil.rmtree(initialized_project / "_nest_context")

        repair = run_cli(["doctor", "--fix"], cwd=initialized_project, timeout=30)

        assert repair.exit_code == 0, repair.stdout
        assert (initialized_project / "_nest_sources").is_dir()
        assert (initialized_project / "_nest_context").is_dir()
        manifest = json.loads(manifest_path.read_text("utf-8"))
        assert manifest["files"] == {}
        after = run_cli(["doctor"], cwd=initialized_project, timeout=30)
        assert "All systems operational" in after.stdout

    def test_doctor_fix_exits_nonzero_when_a_repair_fails(self, initialized_project: Path) -> None:
        agent_dir = initialized_project / ".github" / "agents"
        shutil.rmtree(agent_dir)
        agent_dir.write_text("blocker")

        result = run_cli(["doctor", "--fix"], cwd=initialized_project, timeout=30)

        assert result.exit_code == 1
        assert "✗" in result.stdout
        assert agent_dir.read_text() == "blocker"


def _snapshot(project: Path) -> dict[str, bytes]:
    """Return every file under the project keyed by portable relative path."""
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }
