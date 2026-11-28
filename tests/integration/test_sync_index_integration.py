from pathlib import Path

from nest.core.models import ProcessingResult
from support.project_builder import build_sync_service


class WritingProcessor:
    """Writes a markdown output for every source, like a successful conversion."""

    def process(self, source: Path, output: Path) -> ProcessingResult:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(f"Processed {source.name}")
        return ProcessingResult(source_path=source, status="success", output_path=output)


def test_sync_generates_index_end_to_end(tmp_path: Path):
    sources = tmp_path / "_nest_sources"
    (sources / "contracts").mkdir(parents=True)
    (sources / "contracts" / "doc.pdf").write_bytes(b"content")

    build_sync_service(tmp_path, WritingProcessor()).sync()

    index_file = tmp_path / ".nest" / "00_MASTER_INDEX.md"
    assert index_file.exists(), "Index file was not created"
    content = index_file.read_text()
    assert "# Nest Project Index" in content
    # contracts/doc.pdf -> contracts/doc.md, relative to the context directory
    assert "contracts/doc.md" in content
    assert "| File | Lines | Description |" in content
    assert "<!-- nest:index-table-start -->" in content
    assert "<!-- nest:index-table-end -->" in content
