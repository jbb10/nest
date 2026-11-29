"""Tests for IndexService master index generation, persistence and parsing."""

import re
from pathlib import Path

from nest.adapters.filesystem import FileSystemAdapter
from nest.core.models import FileMetadata
from nest.services.index_service import IndexService, parse_index_descriptions


def _meta(path: str, lines: int = 10, content_hash: str = "abc123") -> FileMetadata:
    return FileMetadata(
        path=path,
        content_hash=content_hash,
        lines=lines,
        headings=[],
        first_paragraph="",
        table_columns=[],
    )


def _service(root: Path) -> IndexService:
    return IndexService(filesystem=FileSystemAdapter(), project_root=root)


def test_index_lists_files_sorted_with_counts_and_descriptions(tmp_path):
    files = [
        _meta("z.md", lines=1, content_hash="z1"),
        _meta("contracts/beta.md", lines=50, content_hash="changed"),
        _meta("Reports/q3.md", lines=200, content_hash="same"),
        _meta("contracts/alpha.md", lines=100),
    ]

    content = _service(tmp_path).generate_content(
        files,
        old_descriptions={
            "Reports/q3.md": "Quarterly numbers",
            "contracts/beta.md": "Stale text",
            "gone.md": "Removed file",
            "z.md": "Orphan without hint",
        },
        old_hints={"Reports/q3.md": "same", "contracts/beta.md": "old", "gone.md": "x"},
    )

    rows = [line for line in content.splitlines() if line.startswith("| ") and "---" not in line]
    assert rows == [
        "| File | Lines | Description |",
        "| contracts/alpha.md | 100 |  |",
        "| contracts/beta.md | 50 |  |",
        "| Reports/q3.md | 200 | Quarterly numbers |",
        "| z.md | 1 |  |",
    ]
    assert "Files: 4" in content
    assert content.startswith("# Nest Project Index\n")
    assert re.search(r"Generated: \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", content)
    assert content.endswith("\n")
    assert "gone.md" not in content
    assert "00_INDEX_HINTS.yaml" not in content


def test_empty_index_has_zero_files_and_no_rows(tmp_path):
    content = _service(tmp_path).generate_content([], old_descriptions={}, old_hints={})

    assert "Files: 0" in content
    assert parse_index_descriptions(content) == {}


def test_written_index_round_trips_descriptions_through_parser(tmp_path):
    service = _service(tmp_path)
    assert service.read_index_content() == ""

    service.write_index(
        service.generate_content(
            [_meta("doc.md", content_hash="h")],
            old_descriptions={"doc.md": "Kept | with pipe"},
            old_hints={"doc.md": "h"},
        )
    )

    assert (tmp_path / ".nest" / "00_MASTER_INDEX.md").is_file()
    assert parse_index_descriptions(service.read_index_content()) == {"doc.md": "Kept | with pipe"}


def test_parser_reads_table_skipping_header_malformed_rows_and_missing_markers():
    table = (
        "# Index\n\n"
        "<!-- nest:index-table-start -->\n"
        "| File | Lines | Description |\n"
        "|------|------:|-------------|\n"
        "bad row\n"
        "| doc.md | 100 | Input | output mapping |\n"
        "| notes.txt | 42 |  |\n"
        "<!-- nest:index-table-end -->\n"
    )

    assert parse_index_descriptions(table) == {
        "doc.md": "Input | output mapping",
        "notes.txt": "",
    }
    assert parse_index_descriptions("# Index\n\nSome content\n") == {}


def test_index_that_cannot_be_read_reads_as_empty(tmp_path: Path) -> None:
    (tmp_path / ".nest" / "00_MASTER_INDEX.md").mkdir(parents=True)

    assert _service(tmp_path).read_index_content() == ""
