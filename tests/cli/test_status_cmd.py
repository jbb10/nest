"""`nest status` through the real parser."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from nest.adapters.manifest import ManifestAdapter
from nest.cli.main import app

runner = CliRunner()


@pytest.mark.parametrize(
    "verbose_flag", [[], ["--verbose"], ["-v"]], ids=["plain", "long", "short"]
)
def test_status_outside_a_project_fails_with_next_action_for_every_verbose_spelling(
    tmp_path: Path, verbose_flag: list[str]
) -> None:
    """Regression: typer 0.26+ vendors Click, and a standalone-Click option crashed parsing.

    The controlled `typer.Exit(1)` surfaces as SystemExit, never as a parse error.
    """
    result = runner.invoke(app, ["status", "--dir", str(tmp_path), *verbose_flag])

    assert result.exit_code == 1
    assert "No Nest project found" in result.output
    assert "nest init" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_status_reads_the_project_named_by_dir_not_the_working_directory(tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / "_nest_sources").mkdir(parents=True)
    (project / "_nest_sources" / "notes.txt").write_text("notes\n")
    ManifestAdapter().create(project)

    result = runner.invoke(app, ["status", "--dir", str(project)])

    assert result.exit_code == 0, result.output
    assert "Nest Project" in result.output
    assert "Total files: 1" in result.output
    assert "New: 1" in result.output
    assert "Run `nest sync` to process 1 pending files" in result.output
