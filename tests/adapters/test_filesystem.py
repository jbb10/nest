"""Tests for FileSystemAdapter on real files."""

from __future__ import annotations

from pathlib import Path

from nest.adapters.filesystem import FileSystemAdapter


class TestFileLifecycle:
    def test_create_write_read_append_exists_and_delete(self, tmp_path: Path) -> None:
        adapter = FileSystemAdapter()
        path = tmp_path / "a" / "b" / "notes.txt"

        assert adapter.exists(path) is False
        adapter.create_directory(path.parent)
        adapter.write_text(path, "Initial")
        adapter.append_text(path, " appended")

        assert adapter.exists(path) is True
        assert adapter.read_text(path) == "Initial appended"

        adapter.delete_file(path)
        assert adapter.exists(path) is False
        adapter.delete_file(path)  # deleting a missing file is not an error

    def test_write_text_keeps_lf_bytes_and_utf8_on_every_platform(self, tmp_path: Path) -> None:
        adapter = FileSystemAdapter()
        path = tmp_path / "møde.txt"

        adapter.write_text(path, "Møde med Jóhann\nStraße nach München\n")

        assert path.read_bytes() == "Møde med Jóhann\nStraße nach München\n".encode()

    def test_append_text_preserves_unicode(self, tmp_path: Path) -> None:
        adapter = FileSystemAdapter()
        path = tmp_path / "unicode.txt"

        adapter.write_text(path, "Line 1: café\n")
        adapter.append_text(path, "Line 2: naïve résumé\n")

        assert adapter.read_text(path) == "Line 1: café\nLine 2: naïve résumé\n"


class TestListFiles:
    def test_lists_sorted_visible_files_recursively(self, tmp_path: Path) -> None:
        adapter = FileSystemAdapter()
        for name in ("c.txt", "a.txt", "sub/b.pdf", ".hidden", "sub/.hidden_nested"):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        (tmp_path / "sub" / "empty_dir").mkdir()

        assert adapter.list_files(tmp_path) == [
            tmp_path / "a.txt",
            tmp_path / "c.txt",
            tmp_path / "sub" / "b.pdf",
        ]

    def test_empty_directory_lists_nothing(self, tmp_path: Path) -> None:
        assert FileSystemAdapter().list_files(tmp_path) == []


class TestPathMirroring:
    def test_output_path_mirrors_nesting_and_becomes_markdown(self, tmp_path: Path) -> None:
        adapter = FileSystemAdapter()
        raw = tmp_path / "raw"
        out = tmp_path / "out"
        source = raw / "legal" / "2024" / "agreement.docx"

        assert adapter.get_relative_path(source, raw) == Path("legal/2024/agreement.docx")
        assert (
            adapter.compute_output_path(source, raw, out) == out / "legal" / "2024" / "agreement.md"
        )
        assert adapter.compute_output_path(raw / "top.pdf", raw, out) == out / "top.md"
