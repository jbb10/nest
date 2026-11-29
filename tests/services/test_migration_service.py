"""MetadataMigrationService tests on real legacy project directories."""

from pathlib import Path

from nest.core.paths import CONTEXT_DIR, NEST_META_DIR
from nest.services.migration_service import MetadataMigrationService


def _legacy_project(root: Path) -> None:
    """Lay out every legacy metadata file, including hints under the context folder."""
    context = root / CONTEXT_DIR
    context.mkdir()
    (root / ".nest_manifest.json").write_text('{"manifest": true}')
    (root / ".nest_errors.log").write_text("error log content")
    (context / "00_MASTER_INDEX.md").write_text("# Index")
    (context / "00_INDEX_HINTS.yaml").write_text("hints: true")
    (context / "00_GLOSSARY_HINTS.yaml").write_text("glossary: true")


def test_legacy_layout_is_detected_only_by_the_legacy_manifest(tmp_path: Path) -> None:
    service = MetadataMigrationService()
    assert service.detect_legacy_layout(tmp_path) is False

    (tmp_path / NEST_META_DIR).mkdir()
    (tmp_path / NEST_META_DIR / "manifest.json").write_text("{}")
    assert service.detect_legacy_layout(tmp_path) is False

    (tmp_path / ".nest_manifest.json").write_text("{}")
    assert service.detect_legacy_layout(tmp_path) is True


def test_migrate_moves_every_legacy_file_into_the_meta_directory(tmp_path: Path) -> None:
    _legacy_project(tmp_path)

    result = MetadataMigrationService().migrate(tmp_path)

    assert result.migrated is True
    assert result.errors == []
    assert len(result.files_moved) == 5
    meta = tmp_path / NEST_META_DIR
    assert (meta / "manifest.json").read_text() == '{"manifest": true}'
    assert (meta / "errors.log").read_text() == "error log content"
    assert (meta / "00_MASTER_INDEX.md").read_text() == "# Index"
    assert (meta / "00_INDEX_HINTS.yaml").read_text() == "hints: true"
    assert (meta / "00_GLOSSARY_HINTS.yaml").read_text() == "glossary: true"
    assert list((tmp_path / CONTEXT_DIR).iterdir()) == []
    assert not (tmp_path / ".nest_manifest.json").exists()
    assert not (tmp_path / ".nest_errors.log").exists()


def test_migrate_a_partial_layout_moves_only_what_exists_and_is_then_a_noop(
    tmp_path: Path,
) -> None:
    (tmp_path / ".nest_manifest.json").write_text('{"manifest": true}')
    service = MetadataMigrationService()

    first = service.migrate(tmp_path)
    second = service.migrate(tmp_path)

    assert first.migrated is True
    assert len(first.files_moved) == 1
    assert ".nest_manifest.json" in first.files_moved[0]
    assert sorted(p.name for p in (tmp_path / NEST_META_DIR).iterdir()) == ["manifest.json"]
    assert (second.migrated, second.files_moved, second.errors) == (False, [], [])


def test_migrate_keeps_the_existing_destination_and_removes_the_legacy_copy(
    tmp_path: Path,
) -> None:
    (tmp_path / ".nest_manifest.json").write_text('{"old": true}')
    meta = tmp_path / NEST_META_DIR
    meta.mkdir()
    (meta / "manifest.json").write_text('{"new": true}')

    result = MetadataMigrationService().migrate(tmp_path)

    assert not (tmp_path / ".nest_manifest.json").exists()
    assert (meta / "manifest.json").read_text() == '{"new": true}'
    assert result.migrated is True
    assert "removed" in result.files_moved[0]


def test_migrate_rewrites_a_legacy_gitignore_and_keeps_unrelated_lines(tmp_path: Path) -> None:
    gitignore = tmp_path / ".gitignore"
    gitignore.write_text("*.pyc\n.nest_manifest.json\n.nest_errors.log\n_nest_sources/\n")

    MetadataMigrationService().migrate(tmp_path)

    assert gitignore.read_text().splitlines() == ["*.pyc", "_nest_sources/", ".nest/"]


def test_migrate_creates_the_gitignore_and_does_not_duplicate_entries(tmp_path: Path) -> None:
    service = MetadataMigrationService()

    service.migrate(tmp_path)
    service.migrate(tmp_path)

    lines = (tmp_path / ".gitignore").read_text().splitlines()
    assert lines.count(".nest/") == 1
    assert lines.count("_nest_sources/") == 1
