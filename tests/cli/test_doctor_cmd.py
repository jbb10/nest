"""Doctor command tests through the real Typer app on a temporary project."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.agents.vscode_writer import VSCodeAgentWriter
from nest.cli.main import app
from nest.core.paths import AGENT_DIR, AGENT_FILES

runner = CliRunner()


class CachedModels:
    """Model cache reporting a complete cache, so doctor never downloads."""

    def are_models_cached(self) -> bool:
        return True

    def get_cache_path(self) -> Path:
        return Path("models-cache")

    def get_cache_size(self) -> int:
        return 1_800_000_000

    def get_cache_status(self) -> str:
        return "exists"

    def download_if_needed(self, progress: bool = True) -> bool:
        return False


@pytest.fixture(autouse=True)
def _cached_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nest.adapters.docling_downloader.DoclingModelDownloader", CachedModels)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "_nest_sources").mkdir()
    (tmp_path / "_nest_context").mkdir()
    ManifestAdapter().create(tmp_path)
    VSCodeAgentWriter(FileSystemAdapter()).generate_all(tmp_path / AGENT_DIR)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_doctor_outside_a_project_reports_environment_and_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "Environment" in result.output
    assert "Run in a Nest project for full diagnostics" in result.output
    assert list(tmp_path.iterdir()) == []


def test_doctor_reports_issues_without_changing_the_project(project: Path) -> None:
    (project / AGENT_DIR / AGENT_FILES[0]).unlink()

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "Agent files missing" in result.output
    assert "nest doctor --fix" in result.output
    assert not (project / AGENT_DIR / AGENT_FILES[0]).exists()


def test_doctor_fix_repairs_the_project_files(project: Path) -> None:
    (project / ".nest" / "manifest.json").write_text("{broken", encoding="utf-8")
    (project / AGENT_DIR / AGENT_FILES[0]).unlink()

    result = runner.invoke(app, ["doctor", "--fix"])

    assert result.exit_code == 0, result.output
    assert (project / AGENT_DIR / AGENT_FILES[0]).is_file()
    assert json.loads((project / ".nest" / "manifest.json").read_text("utf-8"))["files"] == {}


def test_doctor_fix_exits_1_when_a_repair_fails(project: Path) -> None:
    agent_dir = project / AGENT_DIR
    for name in AGENT_FILES:
        (agent_dir / name).unlink()
    agent_dir.rmdir()
    agent_dir.write_text("blocker", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "--fix"])

    assert result.exit_code == 1
    assert "✗" in result.output
