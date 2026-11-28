"""Tests for checksum computation module."""

from pathlib import Path

import pytest

from nest.core.checksum import compute_sha256


def test_known_digest_for_known_content(tmp_path: Path) -> None:
    path = tmp_path / "test.txt"
    path.write_bytes(b"abc")

    assert compute_sha256(path) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_empty_file_has_the_empty_digest(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_bytes(b"")

    assert compute_sha256(path) == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


@pytest.mark.parametrize("chunk_size", [4, 7, 64 * 1024])
def test_chunked_reads_with_a_remainder_match_the_whole_file_digest(
    tmp_path: Path, chunk_size: int
) -> None:
    path = tmp_path / "large.bin"
    path.write_bytes(bytes(range(256)) * 400)  # 102400 bytes, not a multiple of 7

    assert compute_sha256(path, chunk_size=chunk_size) == compute_sha256(path, chunk_size=1 << 20)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        compute_sha256(tmp_path / "does_not_exist.txt")
