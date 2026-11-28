"""Tests for the convert command CLI."""

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from nest.cli.main import app
from nest.core.models import (
    Activity,
    ConvertResult,
    ConvertSkip,
    DiscoveredFile,
)

runner = CliRunner()


def _make_plan(root: Path, pending: int = 0, skipped: int = 0) -> MagicMock:
    """Build a mock ConvertPlan with real DiscoveredFile lists."""
    plan = MagicMock()
    plan.root = root
    plan.pending = [
        DiscoveredFile(path=root / f"file{i}.pdf", status="new", checksum=f"sum{i}")
        for i in range(pending)
    ]
    plan.skipped = [
        DiscoveredFile(
            path=root / f"skip{i}.txt",
            status="new",
            checksum=f"skipsum{i}",
            collision_reason="Text file; left in place",
        )
        for i in range(skipped)
    ]
    return plan


def _make_result(**overrides: object) -> ConvertResult:
    """Build a ConvertResult with defaults for the summary display."""
    defaults: dict[str, object] = {
        "root": Path("/tmp/docs"),
        "processed_count": 2,
        "skipped_count": 1,
        "failed_count": 0,
        "skips": [ConvertSkip(path=Path("/tmp/docs/notes.txt"), reason="Text file; left in place")],
        "failures": [],
    }
    defaults.update(overrides)
    return ConvertResult.model_validate(defaults)


class TestConvertCommandRun:
    """Convert policy that needs the CLI: per-document warnings and LLM flag validation."""

    @patch("nest.cli.convert_cmd.create_convert_service")
    def test_convert_attributes_quality_warnings_to_each_document(
        self, mock_create_service: MagicMock, tmp_path: Path
    ) -> None:
        service = mock_create_service.return_value
        service.plan.return_value = _make_plan(tmp_path, pending=2)

        def execute(plan, progress_callback, activity_callback):
            for index, source in enumerate(plan.pending, start=1):
                activity_callback(
                    Activity(stage="converting", files=[source.path], current=index, total=2)
                )
                logging.getLogger("MatchingPostProcessor").warning(
                    "1 of 514 pdf cells matched neither a row nor a column band and were dropped"
                )
                progress_callback(source.path.name)
            return _make_result(root=tmp_path, processed_count=2, skipped_count=0, skips=[])

        service.execute.side_effect = execute
        result = runner.invoke(app, ["convert", str(tmp_path), "--no-llm"])

        assert result.exit_code == 0, result.output
        summary = result.output.split("Review recommended:")[1]
        assert "file0.pdf" in summary
        assert "file1.pdf" in summary
        assert summary.count("Table extraction dropped some content") == 2
        assert "MatchingPostProcessor" not in result.output

    @patch("nest.cli.convert_cmd.create_convert_service")
    def test_convert_llm_only_conflicts_with_no_llm(
        self, mock_create_service: MagicMock, tmp_path: Path
    ) -> None:
        result = runner.invoke(app, ["convert", str(tmp_path), "--llm-only", "--no-llm"])

        assert result.exit_code == 1
        assert "Convert failed" in result.output
        assert "--llm-only cannot be combined with --no-llm" in result.output
        mock_create_service.assert_not_called()

    def test_convert_llm_only_requires_llm(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["convert", str(tmp_path), "--llm-only"])

        assert result.exit_code == 1
        assert "Convert failed" in result.output
        assert "--llm-only requires an LLM vision model" in result.output
        assert "nest config llm" in result.output
