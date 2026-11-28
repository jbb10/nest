"""OutputMirrorService tests on a real filesystem.

The Docling processor is replaced by a small writer because conversion itself
is covered by the native E2E tests; routing, path mirroring and passthrough
copying run for real.
"""

from pathlib import Path

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.passthrough_processor import PassthroughProcessor
from nest.core.models import ProcessingResult
from nest.services.output_service import OutputMirrorService


class WritingConverter:
    """Stand-in converter that writes markdown at the requested output path."""

    def __init__(self, *, fail_with: str | None = None) -> None:
        self.fail_with = fail_with
        self.calls: list[tuple[Path, Path]] = []

    def process(self, source: Path, output: Path) -> ProcessingResult:
        self.calls.append((source, output))
        if self.fail_with is not None:
            return ProcessingResult(source_path=source, status="failed", error=self.fail_with)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(f"# Converted from {source.name}", encoding="utf-8")
        return ProcessingResult(source_path=source, status="success", output_path=output)


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    sources = tmp_path / "_nest_sources"
    sources.mkdir()
    return sources, tmp_path / "_nest_context"


def _service(converter: WritingConverter, *, passthrough: bool = True) -> OutputMirrorService:
    return OutputMirrorService(
        FileSystemAdapter(), converter, PassthroughProcessor() if passthrough else None
    )


def test_converted_documents_are_mirrored_with_an_md_suffix_and_overwritten(
    dirs: tuple[Path, Path],
) -> None:
    sources, context = dirs
    source = sources / "contracts" / "2024" / "alpha.final.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    root_level = sources / "root.docx"
    root_level.write_bytes(b"docx")
    converter = WritingConverter()
    service = _service(converter)

    first = service.process_file(source, sources, context)
    top = service.process_file(root_level, sources, context)
    expected = context / "contracts" / "2024" / "alpha.final.md"
    expected.write_text("stale", encoding="utf-8")
    again = service.process_file(source, sources, context)

    assert first.status == "success"
    assert top.output_path == context / "root.md"
    assert again.output_path == expected
    assert expected.read_text(encoding="utf-8") == "# Converted from alpha.final.pdf"
    assert converter.calls[0] == (source, expected)


@pytest.mark.parametrize("name", ["notes.txt", "config.yaml", "readme.md"])
def test_text_files_are_copied_unchanged_to_the_mirrored_path_without_conversion(
    dirs: tuple[Path, Path], name: str
) -> None:
    sources, context = dirs
    source = sources / "team" / name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"line one\r\nline two\n")
    converter = WritingConverter()

    result = _service(converter).process_file(source, sources, context)

    assert result.status == "success"
    assert result.output_path == context / "team" / name
    assert (context / "team" / name).read_bytes() == b"line one\r\nline two\n"
    assert converter.calls == []


def test_a_text_file_fails_when_no_passthrough_processor_is_configured(
    dirs: tuple[Path, Path],
) -> None:
    sources, context = dirs
    source = sources / "notes.txt"
    source.write_text("x", encoding="utf-8")

    result = _service(WritingConverter(), passthrough=False).process_file(source, sources, context)

    assert result.status == "failed"
    assert "not configured" in (result.error or "")
    assert not context.exists()


def test_conversion_failure_is_returned_and_writes_nothing(dirs: tuple[Path, Path]) -> None:
    sources, context = dirs
    source = sources / "bad.pdf"
    source.write_bytes(b"corrupt")

    result = _service(WritingConverter(fail_with="Corrupt PDF")).process_file(
        source, sources, context
    )

    assert result.status == "failed"
    assert result.error == "Corrupt PDF"
    assert not context.exists()
