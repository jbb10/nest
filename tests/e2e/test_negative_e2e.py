"""E2E tests for failed documents in a real Docling sync.

Project-level refusals (no project, empty sources, unsupported types) are covered
in-process by tests/integration/test_sync_cli.py and test_sync_index_integration.py.
"""

import shutil
from pathlib import Path

import pytest

from .conftest import run_cli, skip_without_docling


@pytest.mark.e2e
@skip_without_docling
class TestFailedDocumentsE2E:
    """A corrupt source fails its own document; the on-error mode decides what follows."""

    @pytest.fixture
    def corrupt_then_valid(self, initialized_project: Path) -> Path:
        """Corrupt PDF and corrupt raster ordered before a valid DOCX."""
        fixtures_dir = Path(__file__).parent / "fixtures"
        sources = initialized_project / "_nest_sources"
        shutil.copy(fixtures_dir / "corrupt.pdf", sources / "a_corrupt.pdf")
        (sources / "b_corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
        shutil.copy(fixtures_dir / "summary.docx", sources / "c_valid.docx")
        return initialized_project

    def test_skip_mode_fails_corrupt_documents_but_still_prepares_later_ones(
        self, corrupt_then_valid: Path
    ) -> None:
        result = run_cli(["sync"], cwd=corrupt_then_valid)

        assert result.exit_code == 1, result.stdout + result.stderr
        assert "Failed:    2" in result.stdout
        assert "Sync finished with failures" in result.stdout
        context = corrupt_then_valid / "_nest_context"
        assert "Summary Document" in (context / "c_valid.md").read_text(encoding="utf-8")
        assert not (context / "a_corrupt.md").exists()
        assert not (context / "b_corrupt.md").exists()
        error_log = (corrupt_then_valid / ".nest" / "errors.log").read_text()
        assert "a_corrupt.pdf" in error_log
        assert "b_corrupt.png" in error_log

    def test_fail_mode_stops_at_the_first_failure(self, corrupt_then_valid: Path) -> None:
        result = run_cli(["sync", "--on-error", "fail"], cwd=corrupt_then_valid)

        assert result.exit_code == 1, result.stdout + result.stderr
        assert not (corrupt_then_valid / "_nest_context" / "c_valid.md").exists()
        assert "a_corrupt.pdf" in (corrupt_then_valid / ".nest" / "errors.log").read_text()
