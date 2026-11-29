"""Unit tests for progress bar helpers.

Tests for SyncProgress class used during sync command.
"""

from io import StringIO

import pytest
from rich.console import Console

from nest.ui.progress import SyncProgress


class TestSyncProgress:
    """Tests for SyncProgress class."""

    @pytest.mark.parametrize("width", [40, 80, 120])
    def test_long_filename_wraps_on_its_own_line(self, width: int) -> None:
        output = StringIO()
        filename = "reports/2024-1015835445 Declaration about access to the parking area [1].pdf"
        console = Console(file=output, width=width, force_terminal=False)
        with SyncProgress(console=console) as progress:
            progress.start(total=77)
            progress.set_activity("Converting document 1 of 77", filename)
        rendered = output.getvalue()
        assert "".join(filename.split()) in "".join(rendered.split())
        assert "File" in rendered
        assert all(len(line) <= width for line in rendered.splitlines())

    def test_setup_does_not_render_an_unknown_count_as_none(self) -> None:
        output = StringIO()
        with SyncProgress(console=Console(file=output)) as progress:
            progress.start(total=None)
            progress.set_activity("Preparing conversion models")
        assert "None" not in output.getvalue()

    def test_completion_does_not_replace_the_current_activity(self) -> None:
        output = StringIO()
        with SyncProgress(console=Console(file=output, width=120)) as progress:
            progress.start(total=2)
            progress.set_activity("Describing images: 2 documents")
            progress.advance("already-complete.pdf")
        assert "already-complete.pdf" not in output.getvalue()
        assert "(1/2)" in output.getvalue()

    def test_activity_is_visible_before_any_file_completes(self) -> None:
        """Ongoing work renders immediately without claiming a completed file."""
        output = StringIO()
        console = Console(file=output, force_terminal=True, width=160, color_system=None)
        with SyncProgress(console=console) as progress:
            progress.start(total=77)
            progress.set_activity("Converting 1/77: report[1].pdf")
            rendered = output.getvalue()
            assert "Converting 1/77: report[1].pdf" in rendered
            assert "(0/77)" in rendered
            assert "(1/77)" not in rendered

    def test_activity_is_logged_without_a_terminal(self) -> None:
        """Piped output includes ongoing activity before the final progress render."""
        output = StringIO()
        console = Console(file=output, force_terminal=False, width=160)
        with SyncProgress(console=console) as progress:
            progress.start(total=2)
            progress.set_activity("Converting 1/2: report.pdf")
            assert "Converting 1/2: report.pdf" in output.getvalue()

    def test_final_render_reports_all_files_completed_out_of_the_total(self) -> None:
        output = StringIO()
        console = Console(file=output, force_terminal=False, width=120)

        with SyncProgress(console=console) as progress:
            progress.start(total=3)
            for name in ("file1.pdf", "file2.pdf", "file3.pdf"):
                progress.advance(name)

        assert "100% (3/3)" in output.getvalue()

    def test_current_file_falls_back_to_the_advanced_filename(self) -> None:
        output = StringIO()
        console = Console(file=output, force_terminal=False, width=120)

        with SyncProgress(console=console) as progress:
            progress.start(total=5)
            progress.advance("contract.pdf")

        assert "contract.pdf" in output.getvalue()

    def test_disabled_progress_prints_nothing(self) -> None:
        output = StringIO()
        console = Console(file=output, force_terminal=True)

        with SyncProgress(console=console, disabled=True) as progress:
            progress.start(total=10)
            progress.set_activity("Converting document 1 of 10", "file.pdf")
            progress.advance("file.pdf")

        assert output.getvalue() == ""
