"""Tests for file change detector."""

from pathlib import Path

import pytest

from nest.core.change_detector import FileChangeDetector


def test_classifies_new_modified_and_unchanged_files_independently() -> None:
    detector = FileChangeDetector(
        {
            "raw_inbox/report.pdf": "hash_a",
            "raw_inbox/report_v2.pdf": "hash_b",
            "raw_inbox/2024/q1/summary.pdf": "hash_c",
        }
    )

    assert detector.classify(Path("raw_inbox/report.pdf"), "hash_a") == "unchanged"
    assert detector.classify(Path("raw_inbox/report_v2.pdf"), "hash_b") == "unchanged"
    assert detector.classify(Path("raw_inbox/2024/q1/summary.pdf"), "hash_c") == "unchanged"
    assert detector.classify(Path("raw_inbox/report.pdf"), "hash_b") == "modified"
    assert detector.classify(Path("raw_inbox/report_new.pdf"), "hash_d") == "new"


def test_everything_is_new_with_an_empty_manifest() -> None:
    assert FileChangeDetector({}).classify(Path("raw_inbox/doc.pdf"), "any_hash") == "new"


def test_absolute_paths_are_rejected() -> None:
    with pytest.raises(ValueError, match="Path must be relative"):
        FileChangeDetector({}).classify(Path("/absolute/path/doc.pdf").absolute(), "hash")
