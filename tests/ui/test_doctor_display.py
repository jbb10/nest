"""Tests for doctor display helpers."""

from collections.abc import Callable
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from nest.services.doctor_service import (
    EnvironmentReport,
    EnvironmentStatus,
    ModelReport,
    ModelStatus,
    ProjectReport,
    ProjectStatus,
    RemediationReport,
    RemediationResult,
)
from nest.ui.doctor_display import (
    display_doctor_report,
    display_issue_summary,
    display_remediation_report,
    display_success_message,
    format_size,
)


def _render_with(render: Callable[[Console], None]) -> str:
    buffer = StringIO()
    console = Console(file=buffer, force_terminal=False, color_system=None, width=120)
    render(console)
    return buffer.getvalue()


def _render_report(
    env_report: EnvironmentReport,
    model_report: ModelReport | None = None,
    project_report: ProjectReport | None = None,
) -> str:
    buffer = StringIO()
    console = Console(file=buffer, force_terminal=False, color_system=None, width=120)
    display_doctor_report(env_report, console, model_report, project_report)
    return buffer.getvalue()


class TestFormatSize:
    """Tests for human-readable size formatting."""

    def test_format_bytes(self) -> None:
        """Test formatting bytes."""
        assert format_size(100) == "100 B"
        assert format_size(1023) == "1023 B"

    def test_format_kilobytes(self) -> None:
        """Test formatting kilobytes."""
        assert format_size(1024) == "1 KB"
        assert format_size(1024 * 500) == "500 KB"

    def test_format_megabytes(self) -> None:
        """Test formatting megabytes."""
        assert format_size(1024 * 1024) == "1.0 MB"
        assert format_size(1024 * 1024 * 892) == "892.0 MB"

    def test_format_gigabytes(self) -> None:
        """Test formatting gigabytes."""
        assert format_size(1_800_000_000) == "1.7 GB"
        assert format_size(1024 * 1024 * 1024 * 2) == "2.0 GB"


class TestDisplayEnvironmentReport:
    """Tests for the environment section."""

    def test_llm_check_rendered_with_suggestion(self) -> None:
        buffer = StringIO()
        console = Console(file=buffer, force_terminal=False, width=120)
        env_report = EnvironmentReport(
            python=EnvironmentStatus("Python", "pass", "3.11.5"),
            uv=EnvironmentStatus("uv", "pass", "0.4.12"),
            nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
            llm=EnvironmentStatus(
                "LLM",
                "warning",
                "not configured",
                message="NEST_AI_API_KEY no longer read",
                suggestion="Run `nest config llm` to rewrite your shell configuration",
            ),
        )

        display_doctor_report(env_report, console)

        output = buffer.getvalue()
        assert "LLM: not configured" in output
        assert "NEST_AI_API_KEY no longer read" in output
        assert "nest config llm" in output


def _env() -> EnvironmentReport:
    return EnvironmentReport(
        python=EnvironmentStatus("Python", "pass", "3.11.5"),
        uv=EnvironmentStatus("uv", "pass", "0.4.12"),
        nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
    )


def _models(
    *, cached: bool, cache_status: str, size: int | None = None, suggestion: str | None = None
) -> ModelReport:
    return ModelReport(
        models=ModelStatus(
            cached=cached,
            size_bytes=size,
            cache_path=Path("/cache/docling/models"),
            cache_status=cache_status,
            suggestion=suggestion,
        )
    )


class TestDisplayModelReport:
    """The ML Models section reports cache state, size, path and the next action."""

    def test_cached_models_show_size_and_path(self) -> None:
        output = _render_report(
            _env(), _models(cached=True, cache_status="exists", size=1_800_000_000)
        )

        assert "ML Models" in output
        assert "Models: cached" in output
        assert "1.7 GB" in output
        assert "/cache/docling/models" in output
        assert "nest init" not in output

    @pytest.mark.parametrize("cache_status", ["not_created", "empty"])
    def test_uncached_models_show_the_suggested_action(self, cache_status: str) -> None:
        output = _render_report(
            _env(),
            _models(
                cached=False,
                cache_status=cache_status,
                suggestion="Run `nest init` to download models",
            ),
        )

        assert "Models: not found" in output
        assert "→ Run `nest init` to download models" in output
        assert "/cache/docling/models" in output

    def test_missing_and_empty_caches_are_described_differently(self) -> None:
        missing = _render_report(_env(), _models(cached=False, cache_status="not_created"))
        empty = _render_report(_env(), _models(cached=False, cache_status="empty"))

        assert missing != empty

    def test_section_is_absent_without_a_model_report(self) -> None:
        output = _render_report(_env(), None)

        assert "ML Models" not in output
        assert "Environment" in output


class TestDisplayIssueSummary:
    def test_singular_and_plural_numbered_lists(self) -> None:
        single = _render_with(lambda c: display_issue_summary(["ML models not cached"], c))
        plural = _render_with(
            lambda c: display_issue_summary(["ML models not cached", "Agent files missing"], c)
        )

        assert "1 issue found:" in single
        assert "1. ML models not cached" in single
        assert "nest doctor --fix" in single
        assert "2 issues found:" in plural
        assert "2. Agent files missing" in plural


class TestDisplaySuccessMessage:
    def test_fix_mode_adds_no_repairs_needed(self) -> None:
        plain = _render_with(display_success_message)
        fix = _render_with(lambda console: display_success_message(console, fix_mode=True))

        assert "All systems operational" in plain
        assert "No repairs needed" not in plain
        assert "All systems operational" in fix
        assert "No repairs needed" in fix


class TestDisplayRemediationReport:
    def test_successful_repairs_show_each_message(self) -> None:
        report = RemediationReport(
            [
                RemediationResult("missing_folders", True, True, "Created folders: _nest_sources/"),
                RemediationResult("missing_agent_file", True, True, "Agent file regenerated"),
            ]
        )

        output = _render_with(lambda console: display_remediation_report(report, console))

        assert "2 issues resolved" in output
        assert "Created folders: _nest_sources/" in output
        assert "Agent file regenerated" in output

    def test_failed_repair_shows_its_detail_and_counts(self) -> None:
        report = RemediationReport(
            [
                RemediationResult("missing_folders", True, True, "Created folders"),
                RemediationResult("corrupt_manifest", True, False, "Failed to rebuild manifest"),
            ]
        )

        output = _render_with(lambda console: display_remediation_report(report, console))

        assert "Failed to rebuild manifest" in output
        assert "2 attempted" in output

    def test_nothing_is_shown_when_no_repair_was_attempted(self) -> None:
        declined = RemediationReport([RemediationResult("missing_folders", False, False, "no")])

        assert _render_with(lambda c: display_remediation_report(declined, c)).strip() == ""
        assert _render_with(lambda c: display_remediation_report(RemediationReport([]), c)) == ""


class TestDisplayProjectReport:
    """Tests for project report display functionality."""

    def test_display_doctor_report_with_valid_project(self) -> None:
        """Test display with project report showing valid project."""
        env_report = EnvironmentReport(
            python=EnvironmentStatus("Python", "pass", "3.11.5"),
            uv=EnvironmentStatus("uv", "pass", "0.4.12"),
            nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
        )

        project_report = ProjectReport(
            status=ProjectStatus(
                manifest_status="valid",
                manifest_version="1.0.0",
                current_version="1.0.0",
                agent_file_present=True,
                folders_status="intact",
                meta_folder_present=True,
                legacy_layout_detected=False,
                suggestions=[],
            )
        )

        output = _render_report(env_report, None, project_report)
        assert "Project" in output
        assert "Manifest: valid" in output
        assert "Agent files: all present" in output
        assert "Folders: intact" in output

    def test_display_doctor_report_with_issues(self) -> None:
        """Test display with project report showing multiple issues."""
        env_report = EnvironmentReport(
            python=EnvironmentStatus("Python", "pass", "3.11.5"),
            uv=EnvironmentStatus("uv", "pass", "0.4.12"),
            nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
        )

        project_report = ProjectReport(
            status=ProjectStatus(
                manifest_status="missing",
                manifest_version=None,
                current_version="1.0.0",
                agent_file_present=False,
                folders_status="sources_missing",
                meta_folder_present=True,
                legacy_layout_detected=False,
                suggestions=[
                    "Run `nest init` to create project",
                    "Missing agent files: nest.agent.md, nest-master-researcher.agent.md,"
                    " nest-master-synthesizer.agent.md, nest-master-planner.agent.md",
                    "Run `nest init` to recreate _nest_sources/",
                ],
            )
        )

        output = _render_report(env_report, None, project_report)
        assert "Project" in output
        assert "Manifest: missing" in output
        assert "Agent files: incomplete" in output
        assert "Folders: _nest_sources/ missing" in output
        assert "→ Run `nest init` to create project" in output
        assert "→ Missing agent files: nest.agent.md" in output
        assert "→ Run `nest init` to recreate _nest_sources/" in output

    def test_display_doctor_report_with_version_mismatch(self) -> None:
        """Test display with project report showing version mismatch."""
        env_report = EnvironmentReport(
            python=EnvironmentStatus("Python", "pass", "3.11.5"),
            uv=EnvironmentStatus("uv", "pass", "0.4.12"),
            nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
        )

        project_report = ProjectReport(
            status=ProjectStatus(
                manifest_status="version_mismatch",
                manifest_version="0.9.0",
                current_version="1.0.0",
                agent_file_present=True,
                folders_status="intact",
                meta_folder_present=True,
                legacy_layout_detected=False,
                suggestions=["Run `nest update` to migrate"],
            )
        )

        output = _render_report(env_report, None, project_report)
        assert "Project" in output
        assert "Manifest: v0.9.0" in output
        assert "migration available" in output
        assert "→ Run `nest update` to migrate" in output
