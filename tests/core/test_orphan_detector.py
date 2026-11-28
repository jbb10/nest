"""OrphanDetector tests on a real directory tree.

An output is an orphan only when the manifest tracks it and its source is gone.
Untracked files are user-curated and always preserved.
"""

from pathlib import Path

from nest.core.orphan_detector import OrphanDetector


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    return path


def test_only_tracked_outputs_with_a_missing_source_are_orphans(tmp_path: Path) -> None:
    sources = tmp_path / "_nest_sources"
    output_dir = tmp_path / "_nest_context"
    _touch(sources / "present.pdf")
    tracked_present = _touch(output_dir / "present.md")
    tracked_missing = _touch(output_dir / "missing.md")
    nested_missing = _touch(output_dir / "reports/2024/gone.md")
    curated = _touch(output_dir / "my-notes.md")
    index_like = _touch(output_dir / "00_MASTER_INDEX.md")
    manifest_sources = {
        sources / "present.pdf": "present.md",
        sources / "missing.pdf": "missing.md",
        sources / "reports/2024/gone.pdf": "reports/2024/gone.md",
    }
    output_files = [tracked_present, tracked_missing, nested_missing, curated, index_like]

    orphans = OrphanDetector().detect(output_files, manifest_sources, output_dir)

    assert orphans == [tracked_missing, nested_missing]


def test_an_empty_context_directory_has_no_orphans(tmp_path: Path) -> None:
    manifest_sources = {tmp_path / "_nest_sources" / "a.pdf": "a.md"}

    assert OrphanDetector().detect([], manifest_sources, tmp_path / "_nest_context") == []
