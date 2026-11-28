"""E2E tests for the convert command.

Tests run the actual CLI via subprocess with real file I/O and real Docling
processing, in isolated temporary workspaces outside any Nest project.
"""

import shutil
import threading
from pathlib import Path

import pytest

from support.loopback_llm import DEFAULT_VISION_DESCRIPTION, LoopbackLLMServer, RecordedRequest

from .conftest import run_cli, skip_without_docling

_FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _copy_fixture(name: str, dest: Path) -> Path:
    """Copy a fixture file to dest (creating parents) and return the target path."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(_FIXTURES_DIR / name, dest)
    return dest


@pytest.mark.e2e
@skip_without_docling
class TestConvertE2E:
    """E2E tests for nest convert outside any project.

    These tests require Docling models to be downloaded.
    """

    def test_convert_places_output_next_to_original_then_skips_until_forced(
        self, fresh_temp_dir: Path
    ) -> None:
        """First run writes next to the original with no project artifacts; a rerun keeps a
        tampered output; --force regenerates it."""
        _copy_fixture("quarterly.pdf", fresh_temp_dir / "reports" / "q1.pdf")
        output_md = fresh_temp_dir / "reports" / "q1.md"

        first = run_cli(["convert", "reports/q1.pdf"], cwd=fresh_temp_dir)
        assert first.exit_code == 0, f"stdout: {first.stdout}\nstderr: {first.stderr}"
        assert "Converted: 1" in first.stdout
        assert "Quarterly Report Q4 2025" in output_md.read_text(encoding="utf-8")
        assert not (fresh_temp_dir / ".nest").exists()
        assert not (fresh_temp_dir / "_nest_context").exists()
        assert list(fresh_temp_dir.rglob("manifest.json")) == []

        output_md.write_text("tampered\n", encoding="utf-8")
        second = run_cli(["convert", "reports/q1.pdf"], cwd=fresh_temp_dir)
        assert second.exit_code == 0, f"stdout: {second.stdout}\nstderr: {second.stderr}"
        assert "Converted: 0" in second.stdout
        assert "Skipped:   1" in second.stdout
        assert "Outputs already present: 1" in second.stdout
        assert output_md.read_text(encoding="utf-8") == "tampered\n"

        forced = run_cli(["convert", "reports/q1.pdf", "--force"], cwd=fresh_temp_dir)
        assert forced.exit_code == 0, f"stdout: {forced.stdout}\nstderr: {forced.stderr}"
        assert "Converted: 1" in forced.stdout
        assert "Quarterly Report Q4 2025" in output_md.read_text(encoding="utf-8")

    def test_convert_corrupt_file_fails_while_others_convert_into_the_mirrored_output(
        self, fresh_temp_dir: Path
    ) -> None:
        """A corrupt file fails with a reason and non-zero exit; later documents still convert
        into the --output tree alongside copied text, and originals stay untouched."""
        docs = fresh_temp_dir / "docs"
        _copy_fixture("corrupt.pdf", docs / "a" / "corrupt.pdf")
        _copy_fixture("summary.docx", docs / "b" / "valid.docx")
        (docs / "notes.txt").write_text("original notes\n", encoding="utf-8", newline="\n")

        result = run_cli(["convert", "docs", "--output", "out"], cwd=fresh_temp_dir)

        assert result.exit_code != 0, (
            f"Expected non-zero exit with a failure, got 0: {result.stdout}"
        )
        out = fresh_temp_dir / "out"
        assert "Summary Document" in (out / "b" / "valid.md").read_text(encoding="utf-8")
        assert (out / "notes.txt").read_text() == "original notes\n"
        assert not (out / "a" / "corrupt.md").exists()
        assert not (docs / "b" / "valid.md").exists()
        assert "Failed:    1" in result.stdout
        assert "corrupt.pdf" in result.stdout
        assert "Converted: 2" in result.stdout

    def test_convert_vision_reports_activity_and_completes_batches(
        self, fresh_temp_dir: Path
    ) -> None:
        """Real PDF conversion reports work and finishes a batch before reading more PDFs."""
        for number in range(5):
            fixture = "image_doc.pdf" if number == 0 else "quarterly.pdf"
            _copy_fixture(fixture, fresh_temp_dir / f"report-{number}.pdf")

        with LoopbackLLMServer(vision_reply=DEFAULT_VISION_DESCRIPTION) as server:
            result = run_cli(
                ["convert", "."],
                cwd=fresh_temp_dir,
                timeout=300,
                env=server.env_vars(),
            )

        assert result.exit_code == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert server.call_count > 0
        assert "Preparing conversion models" in result.stdout
        assert "Converting document 1 of 5" in result.stdout
        assert result.stdout.index("Describing images: 4 documents") < result.stdout.index(
            "Converting document 5 of 5"
        )
        assert "Describing images: 1 document" in result.stdout
        assert "Converted: 5" in result.stdout
        for number in range(5):
            assert (fresh_temp_dir / f"report-{number}.md").stat().st_size > 0
        assert DEFAULT_VISION_DESCRIPTION in (fresh_temp_dir / "report-0.md").read_text()
        assert "Images described:" in result.stdout

    @pytest.mark.parametrize("verbose", [False, True])
    def test_convert_no_llm_skips_image_descriptions(
        self, fresh_temp_dir: Path, verbose: bool
    ) -> None:
        """--no-llm converts without any LLM call or description."""
        _copy_fixture("image_doc.pdf", fresh_temp_dir / "image_doc.pdf")

        args = ["convert", "image_doc.pdf", "--no-llm"]
        if verbose:
            args.append("--verbose")
        with LoopbackLLMServer(vision_reply=DEFAULT_VISION_DESCRIPTION) as server:
            result = run_cli(
                args,
                cwd=fresh_temp_dir,
                timeout=300,
                env=server.env_vars(),
            )

        assert result.exit_code == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert server.call_count == 0, "Expected no LLM calls with --no-llm"
        output = result.stdout + result.stderr
        assert ("INFO [RapidOCR]" in output) is verbose, output
        if not verbose:
            for diagnostic in (
                "[RapidOCR]",
                "UserWarning:",
                "Loading weights:",
                "slow image processor",
            ):
                assert diagnostic not in output, output
        content = (fresh_temp_dir / "image_doc.md").read_text()
        assert DEFAULT_VISION_DESCRIPTION not in content
        assert "disabled (--no-llm)" in result.stdout


@pytest.mark.e2e
class TestConvertLLMOnlyE2E:
    """E2E tests for nest convert --llm-only with a mocked vision model."""

    def test_llm_only_writes_the_model_transcription_without_docling(
        self, fresh_temp_dir: Path
    ) -> None:
        """An image file is prepared from the model's Markdown, without loading Docling models."""
        _copy_fixture("notes.png", fresh_temp_dir / "notes.png")
        transcript = "# Notes\n\n| Metric | Value |\n| --- | --- |\n| Growth | 69% |"

        with LoopbackLLMServer(vision_reply=transcript) as server:
            result = run_cli(
                ["convert", "notes.png", "--llm-only"],
                cwd=fresh_temp_dir,
                env=server.env_vars(),
            )

        assert result.exit_code == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert server.call_count == 1
        assert (fresh_temp_dir / "notes.md").read_text() == transcript + "\n"
        assert "Preparing conversion models" not in result.stdout
        assert "Pages transcribed by the LLM: 1" in result.stdout

    def test_llm_only_unreadable_page_fails_the_whole_multipage_document(
        self, fresh_temp_dir: Path
    ) -> None:
        """One unreadable page of a two-page PDF fails the document and writes nothing."""
        from reportlab.pdfgen import canvas

        pdf = fresh_temp_dir / "two_pages.pdf"
        sheet = canvas.Canvas(str(pdf))
        for number in (1, 2):
            sheet.drawString(72, 700, f"Page {number} of the report")
            sheet.showPage()
        sheet.save()
        seen: list[str] = []
        lock = threading.Lock()

        def reply(request: RecordedRequest) -> str:
            with lock:
                seen.append(request.image_sha256 or "")
                return "NEST_UNREADABLE_PAGE" if len(seen) == 2 else "# A readable page"

        with LoopbackLLMServer(vision_reply=reply) as server:
            result = run_cli(
                ["convert", "two_pages.pdf", "--llm-only"],
                cwd=fresh_temp_dir,
                env=server.env_vars(),
            )

        assert result.exit_code == 1, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert server.call_count >= 2
        assert not (fresh_temp_dir / "two_pages.md").exists()
        assert "could not read 1 of 2 pages" in " ".join((result.stdout + result.stderr).split())
