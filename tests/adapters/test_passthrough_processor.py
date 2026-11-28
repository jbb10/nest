"""Tests for PassthroughProcessor on real files."""

from __future__ import annotations

from pathlib import Path

import pytest

from nest.adapters.passthrough_processor import PassthroughProcessor


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("config.yaml", b"key: value\n"),
        ("crlf.txt", b"line1\r\nline2\r\n"),
        ("latin1.csv", "caf\xe9;1\n".encode("latin-1")),
        ("data.bin", b"\x00\x01\x02\x03\xff"),
    ],
)
def test_copies_bytes_exactly_keeping_extension_and_creating_nested_directories(
    tmp_path: Path, name: str, content: bytes
) -> None:
    source = tmp_path / "source" / name
    source.parent.mkdir(parents=True)
    source.write_bytes(content)
    output = tmp_path / "output" / "a" / "b" / name

    result = PassthroughProcessor().process(source, output)

    assert result.status == "success"
    assert result.source_path == source
    assert result.output_path == output
    assert output.read_bytes() == content


def test_overwrites_existing_output(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("updated content")
    output = tmp_path / "output" / "notes.txt"
    output.parent.mkdir()
    output.write_text("old content")

    result = PassthroughProcessor().process(source, output)

    assert result.status == "success"
    assert output.read_text() == "updated content"


def test_missing_source_fails_without_creating_output(tmp_path: Path) -> None:
    output = tmp_path / "output" / "nonexistent.txt"

    result = PassthroughProcessor().process(tmp_path / "nonexistent.txt", output)

    assert result.status == "failed"
    assert result.error
    assert result.output_path is None
    assert not output.exists()
