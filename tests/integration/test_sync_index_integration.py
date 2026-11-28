"""Sync against a real project directory: passthrough, curated files, hints and index.

Only the document processor is fake. Everything else is the real service graph, so
assertions are about persisted bytes, manifest entries and index rows.
"""

import json
from pathlib import Path

import yaml

from nest.core.models import ProcessingResult, SyncResult
from nest.services.index_service import parse_index_descriptions
from support.project_builder import build_sync_service


class WritingProcessor:
    """Writes a markdown output for every source, like a successful conversion."""

    def __init__(self) -> None:
        self.processed: list[str] = []

    def process(self, source: Path, output: Path) -> ProcessingResult:
        self.processed.append(source.name)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(f"Processed {source.name}")
        return ProcessingResult(source_path=source, status="success", output_path=output)


def _sync(project: Path, processor: WritingProcessor, **options: bool) -> SyncResult:
    result = build_sync_service(project, processor).sync(**options)
    assert isinstance(result, SyncResult)
    return result


def _index_rows(project: Path) -> dict[str, str]:
    """Description by indexed relative path."""
    return parse_index_descriptions((project / ".nest" / "00_MASTER_INDEX.md").read_text())


def _manifest_files(project: Path) -> dict[str, dict[str, object]]:
    return json.loads((project / ".nest" / "manifest.json").read_text())["files"]


def _set_description(project: Path, path: str, description: str) -> None:
    index = project / ".nest" / "00_MASTER_INDEX.md"
    lines = index.read_text().splitlines()
    for number, line in enumerate(lines):
        cells = line.split("|")
        if line.startswith("|") and cells[1].strip() == path:
            cells[-2] = f" {description} "
            lines[number] = "|".join(cells)
    index.write_text("\n".join(lines) + "\n")


def test_sync_generates_index_for_converted_document(tmp_path: Path) -> None:
    sources = tmp_path / "_nest_sources"
    (sources / "contracts").mkdir(parents=True)
    (sources / "contracts" / "doc.pdf").write_bytes(b"content")

    build_sync_service(tmp_path, WritingProcessor()).sync()

    content = (tmp_path / ".nest" / "00_MASTER_INDEX.md").read_text()
    assert "# Nest Project Index" in content
    assert "| File | Lines | Description |" in content
    assert "|------|------:|-------------|" in content
    assert "<!-- nest:index-table-start -->" in content
    assert "<!-- nest:index-table-end -->" in content
    # contracts/doc.pdf -> contracts/doc.md, relative to the context directory
    assert list(_index_rows(tmp_path)) == ["contracts/doc.md"]


def test_passthrough_and_curated_files_through_a_project_lifecycle(tmp_path: Path) -> None:
    sources = tmp_path / "_nest_sources"
    context = tmp_path / "_nest_context"
    (sources / "team").mkdir(parents=True)
    (sources / "team" / "notes.txt").write_bytes(b"team notes\n")
    (sources / "api.yaml").write_bytes(b"openapi: 3.0.0\ninfo:\n  title: Test API\n")
    (sources / "archive.zip").write_bytes(b"PK\x03\x04" + b"\x00" * 100)
    context.mkdir()
    (context / "curated.txt").write_bytes(b"user curated\n")
    (context / "curated.yaml").write_bytes(b"kind: curated\n")
    (context / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
    processor = WritingProcessor()

    first = _sync(tmp_path, processor)

    # Passthrough: exact bytes, mirrored layout, no conversion, unsupported ZIP ignored.
    assert (context / "team" / "notes.txt").read_bytes() == b"team notes\n"
    assert (context / "api.yaml").read_bytes() == b"openapi: 3.0.0\ninfo:\n  title: Test API\n"
    assert processor.processed == []
    assert not (context / "archive.zip").exists()
    assert (first.processed_count, first.failed_count) == (2, 0)
    manifest = _manifest_files(tmp_path)
    assert set(manifest) == {"team/notes.txt", "api.yaml"}
    assert {entry["status"] for entry in manifest.values()} == {"success"}
    # Text files placed directly in context are indexed and preserved; binaries are not indexed.
    assert set(_index_rows(tmp_path)) == {
        "team/notes.txt",
        "api.yaml",
        "curated.txt",
        "curated.yaml",
    }
    assert first.user_curated_count == 2
    assert (context / "diagram.png").exists()

    # Unchanged sources are skipped; a tampered destination is restored only by --force.
    again = _sync(tmp_path, processor)
    assert (again.processed_count, again.skipped_count) == (0, 2)
    (context / "api.yaml").write_bytes(b"tampered\n")
    assert _sync(tmp_path, processor).processed_count == 0
    assert (context / "api.yaml").read_bytes() == b"tampered\n"
    forced = _sync(tmp_path, processor, force=True)
    assert forced.processed_count == 2
    assert (context / "api.yaml").read_bytes() == b"openapi: 3.0.0\ninfo:\n  title: Test API\n"

    # Removing a tracked source removes its output, row and manifest entry, not curated files.
    (sources / "team" / "notes.txt").unlink()
    removed = _sync(tmp_path, processor)
    assert removed.orphans_removed == 1
    assert not (context / "team" / "notes.txt").exists()
    assert "team/notes.txt" not in _manifest_files(tmp_path)
    assert set(_index_rows(tmp_path)) == {"api.yaml", "curated.txt", "curated.yaml"}
    assert (context / "curated.txt").read_bytes() == b"user curated\n"
    assert (context / "curated.yaml").read_bytes() == b"kind: curated\n"


def test_explicit_markdown_wins_over_converted_pdf_with_the_same_output(tmp_path: Path) -> None:
    sources = tmp_path / "_nest_sources"
    sources.mkdir()
    (sources / "report.md").write_text("# User's explicit report content")
    (sources / "report.pdf").write_bytes(b"%PDF-1.4\n")
    processor = WritingProcessor()

    _sync(tmp_path, processor)

    assert (tmp_path / "_nest_context" / "report.md").read_text() == (
        "# User's explicit report content"
    )
    assert processor.processed == []
    manifest = _manifest_files(tmp_path)
    assert manifest["report.md"]["status"] == "success"
    assert manifest["report.pdf"]["status"] == "skipped"
    assert "conflicts" in str(manifest["report.pdf"]["error"]).lower()


def test_hints_describe_sources_and_legacy_glossary_hints_are_removed(tmp_path: Path) -> None:
    sources = tmp_path / "_nest_sources"
    sources.mkdir()
    (sources / "doc.md").write_text("# My Document\n\nFirst paragraph.\n")
    (sources / "data.csv").write_text("Name,Age,City\nJohn,30,NYC\n")
    legacy = tmp_path / ".nest" / "00_GLOSSARY_HINTS.yaml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# Legacy hints\nterms: []\n")
    processor = WritingProcessor()

    _sync(tmp_path, processor)

    hints_text = (tmp_path / ".nest" / "00_INDEX_HINTS.yaml").read_text()
    assert "Auto-generated by nest sync" in hints_text
    entries = {entry["path"]: entry for entry in yaml.safe_load(hints_text)["files"]}
    assert set(entries) == {"doc.md", "data.csv"}
    doc = entries["doc.md"]
    assert len(doc["content_hash"]) == 16
    assert doc["lines"] > 0
    assert [heading["text"] for heading in doc["headings"]] == ["My Document"]
    assert doc["first_paragraph"] == "First paragraph."
    assert entries["data.csv"]["table_columns"] == ["Name", "Age", "City"]

    # Legacy glossary hints are removed, not regenerated, and neither hint file is indexed.
    assert not legacy.exists()
    _sync(tmp_path, processor)
    assert not legacy.exists()
    index = (tmp_path / ".nest" / "00_MASTER_INDEX.md").read_text()
    start = index.index("<!-- nest:index-table-start -->")
    table = index[start : index.index("<!-- nest:index-table-end -->")]
    assert set(_index_rows(tmp_path)) == {"doc.md", "data.csv"}
    for internal in ("00_INDEX_HINTS", "00_GLOSSARY_HINTS", "00_MASTER_INDEX"):
        assert internal not in table


def test_description_survives_unchanged_source_and_clears_for_changed_source(
    tmp_path: Path,
) -> None:
    sources = tmp_path / "_nest_sources"
    sources.mkdir()
    (sources / "stable.txt").write_text("Stable content\n")
    (sources / "edited.txt").write_text("Original content\n")
    processor = WritingProcessor()
    _sync(tmp_path, processor)
    assert _index_rows(tmp_path) == {"stable.txt": "", "edited.txt": ""}
    _set_description(tmp_path, "stable.txt", "Custom stable description")
    _set_description(tmp_path, "edited.txt", "Old description")

    (sources / "edited.txt").write_text("Completely different content now\nWith more lines\n")
    result = _sync(tmp_path, processor)

    assert _index_rows(tmp_path) == {"stable.txt": "Custom stable description", "edited.txt": ""}
    assert result.enrichment_needed == 1
