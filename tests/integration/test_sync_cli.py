"""The real `nest sync` command in-process against a real project directory."""

import hashlib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nest.adapters.manifest import ManifestAdapter
from nest.cli.main import app

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Initialized-looking project with a nested text source and an unsupported archive."""
    ManifestAdapter().create(tmp_path)
    (tmp_path / "_nest_sources" / "team").mkdir(parents=True)
    (tmp_path / "_nest_sources" / "team" / "notes.txt").write_bytes(b"team notes\n")
    (tmp_path / "_nest_sources" / "archive.zip").write_bytes(b"PK\x03\x04")
    return tmp_path


def _summary_count(output: str, label: str) -> int:
    line = next(line for line in output.splitlines() if line.strip().startswith(label))
    return int(line.split(":", 1)[1].split()[0])


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sync_copies_source_and_reports_numeric_summary(project: Path) -> None:
    result = runner.invoke(app, ["sync", "--no-llm", "--dir", str(project)])

    assert result.exit_code == 0, result.output
    assert "Sync complete" in result.output
    assert (project / "_nest_context" / "team" / "notes.txt").read_bytes() == b"team notes\n"
    assert not (project / "_nest_context" / "archive.zip").exists()
    assert _summary_count(result.output, "Processed:") == 1
    assert _summary_count(result.output, "Failed:") == 0
    assert _summary_count(result.output, "Orphans:") == 0

    unchanged = runner.invoke(app, ["sync", "--no-llm", "--dir", str(project)])
    assert unchanged.exit_code == 0, unchanged.output
    assert _summary_count(unchanged.output, "Processed:") == 0
    assert _summary_count(unchanged.output, "Skipped:") == 1


def test_force_restores_a_tampered_destination(project: Path) -> None:
    runner.invoke(app, ["sync", "--no-llm", "--dir", str(project)])
    output = project / "_nest_context" / "team" / "notes.txt"
    output.write_bytes(b"tampered\n")

    assert runner.invoke(app, ["sync", "--no-llm", "--dir", str(project)]).exit_code == 0
    assert output.read_bytes() == b"tampered\n"
    forced = runner.invoke(app, ["sync", "--no-llm", "--force", "--dir", str(project)])

    assert forced.exit_code == 0, forced.output
    assert _summary_count(forced.output, "Processed:") == 1
    assert output.read_bytes() == b"team notes\n"


def test_dry_run_previews_pending_work_and_leaves_the_project_untouched(project: Path) -> None:
    before = {p: _digest(p) for p in project.rglob("*") if p.is_file()}

    result = runner.invoke(app, ["sync", "--dry-run", "--dir", str(project)])

    assert result.exit_code == 0, result.output
    assert "Dry Run Preview" in result.output
    assert "Would process: 1 new, 0 modified" in result.output
    assert "Would skip:    0 unchanged" in result.output
    assert "Would remove:  0 orphans" in result.output
    assert not (project / "_nest_context" / "team" / "notes.txt").exists()
    after = {p: _digest(p) for p in project.rglob("*") if p.is_file()}
    # Only the error log is excluded: its creation during preview is tracked separately.
    assert {p: d for p, d in after.items() if p.name != "errors.log"} == before


def test_invalid_flag_value_is_rejected_in_an_initialized_project(project: Path) -> None:
    result = runner.invoke(app, ["sync", "--on-error", "explode", "--dir", str(project)])

    assert result.exit_code == 2
    assert "Must be 'skip' or 'fail'" in result.output
    assert not (project / "_nest_context" / "team" / "notes.txt").exists()


def test_sync_outside_a_project_names_the_missing_manifest(tmp_path: Path) -> None:
    result = runner.invoke(app, ["sync", "--dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "No Nest project found" in result.output
    assert ".nest/manifest.json not found" in result.output
    assert "nest init" in result.output


def test_empty_sources_sync_reports_zero_documents(tmp_path: Path) -> None:
    ManifestAdapter().create(tmp_path)
    (tmp_path / "_nest_sources").mkdir()

    result = runner.invoke(app, ["sync", "--no-llm", "--dir", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert (
        _summary_count(result.output, "Processed:"),
        _summary_count(result.output, "Failed:"),
    ) == (0, 0)
    assert list((tmp_path / "_nest_context").rglob("*")) == []


def test_stale_pre_rename_variables_point_at_the_current_configuration_command(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEST_AI_API_KEY", "sk-stale")
    monkeypatch.setenv("NEST_AI_MODEL", "old-model")

    result = runner.invoke(app, ["sync", "--dir", str(project)])

    assert result.exit_code == 0, result.output
    assert "not configured (NEST_AI_* ignored; run 'nest config llm')" in result.output
