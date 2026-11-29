"""OrphanService tests on a real project: detection, cleanup and manifest state."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.core.models import FileEntry, Manifest
from nest.core.paths import CONTEXT_DIR, SOURCES_DIR
from nest.services.orphan_service import OrphanService


def _project(root: Path, tracked: dict[str, str], *, sources_present: set[str]) -> Path:
    """Write a project whose manifest maps source keys to outputs.

    Every output exists on disk. Only the sources named in ``sources_present`` exist.
    """
    project = root / "project"
    (project / SOURCES_DIR).mkdir(parents=True)
    for key, output in tracked.items():
        out_path = project / CONTEXT_DIR / output
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(f"# {key}", encoding="utf-8")
        if key in sources_present:
            source = project / SOURCES_DIR / key
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"source")
    manifest = Manifest(
        nest_version="1.0.0",
        files={
            key: FileEntry(
                sha256="abc123", processed_at=datetime.now(UTC), output=output, status="success"
            )
            for key, output in tracked.items()
        },
    )
    ManifestAdapter().save(project, manifest)
    return project


def _service(project: Path) -> OrphanService:
    return OrphanService(FileSystemAdapter(), ManifestAdapter(), project)


@pytest.fixture
def mixed_project(tmp_path: Path) -> Path:
    project = _project(
        tmp_path,
        {
            "present.pdf": "present.md",
            "gone.pdf": "gone.md",
            "reports/2024/nested-gone.docx": "reports/2024/nested-gone.md",
        },
        sources_present={"present.pdf"},
    )
    (project / CONTEXT_DIR / "my-notes.md").write_text("curated", encoding="utf-8")
    (project / CONTEXT_DIR / "00_MASTER_INDEX.md").write_text("# untracked", encoding="utf-8")
    return project


def test_cleanup_deletes_orphans_and_their_manifest_entries_but_keeps_everything_else(
    mixed_project: Path,
) -> None:
    result = _service(mixed_project).cleanup(no_clean=False)

    context = mixed_project / CONTEXT_DIR
    assert result.orphans_detected == ["gone.md", "reports/2024/nested-gone.md"]
    assert result.orphans_removed == result.orphans_detected
    assert result.skipped is False
    assert not (context / "gone.md").exists()
    assert not (context / "reports/2024/nested-gone.md").exists()
    assert (context / "present.md").exists()
    assert (context / "my-notes.md").read_text(encoding="utf-8") == "curated"
    assert (context / "00_MASTER_INDEX.md").exists()
    assert list(ManifestAdapter().load(mixed_project).files) == ["present.pdf"]


def test_no_clean_reports_orphans_and_changes_nothing(mixed_project: Path) -> None:
    before_manifest = (mixed_project / ".nest" / "manifest.json").read_bytes()

    result = _service(mixed_project).cleanup(no_clean=True)

    assert result.orphans_detected == ["gone.md", "reports/2024/nested-gone.md"]
    assert result.orphans_removed == []
    assert result.skipped is True
    assert (mixed_project / CONTEXT_DIR / "gone.md").exists()
    assert (mixed_project / ".nest" / "manifest.json").read_bytes() == before_manifest
    assert _service(mixed_project).detect_orphans() == result.orphans_detected


def test_a_project_without_orphans_is_left_alone(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a.md"}, sources_present={"a.pdf"})

    result = _service(project).cleanup(no_clean=False)

    assert result.orphans_detected == []
    assert (project / CONTEXT_DIR / "a.md").exists()
    assert list(ManifestAdapter().load(project).files) == ["a.pdf"]


def test_failed_entries_never_make_their_output_an_orphan(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a.md"}, sources_present=set())
    manifest = ManifestAdapter().load(project)
    manifest.files["a.pdf"].status = "failed"
    ManifestAdapter().save(project, manifest)

    assert _service(project).detect_orphans() == []


def test_only_untracked_supported_text_files_count_as_user_curated(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a.md"}, sources_present={"a.pdf"})
    context = project / CONTEXT_DIR
    (context / "notes.txt").write_text("n", encoding="utf-8")
    (context / "team").mkdir()
    (context / "team" / "plan.MD").write_text("p", encoding="utf-8")
    (context / "scan.png").write_bytes(b"\x89PNG")

    assert _service(project).count_user_curated_files() == 2


class TestLinkedSources:
    """Outputs of sources reached through links survive while the link target is offline."""

    def test_output_kept_while_linked_folder_is_offline(self, tmp_path: Path) -> None:
        project = _project(
            tmp_path, {"shared/team/notes.txt": "shared/team/notes.txt"}, sources_present=set()
        )
        (project / SOURCES_DIR / "shared").symlink_to(
            tmp_path / "unmounted", target_is_directory=True
        )

        result = _service(project).cleanup(no_clean=False)

        assert result.orphans_detected == []
        assert (project / CONTEXT_DIR / "shared/team/notes.txt").exists()

    def test_output_kept_while_linked_file_is_offline(self, tmp_path: Path) -> None:
        project = _project(tmp_path, {"plan.pdf": "plan.md"}, sources_present=set())
        (project / SOURCES_DIR / "plan.pdf").symlink_to(tmp_path / "unmounted.pdf")

        result = _service(project).cleanup(no_clean=False)

        assert result.orphans_detected == []
        assert (project / CONTEXT_DIR / "plan.md").exists()

    def test_output_removed_when_file_deleted_inside_reachable_linked_folder(
        self, tmp_path: Path
    ) -> None:
        project = _project(
            tmp_path, {"shared/notes.txt": "shared/notes.txt"}, sources_present=set()
        )
        (tmp_path / "shared").mkdir()
        (project / SOURCES_DIR / "shared").symlink_to(tmp_path / "shared", target_is_directory=True)

        result = _service(project).cleanup(no_clean=False)

        assert result.orphans_removed == ["shared/notes.txt"]
        assert not (project / CONTEXT_DIR / "shared/notes.txt").exists()

    def test_output_removed_after_the_link_itself_is_unlinked(self, tmp_path: Path) -> None:
        project = _project(
            tmp_path, {"shared/notes.txt": "shared/notes.txt"}, sources_present=set()
        )
        target = tmp_path / "shared"
        target.mkdir()
        (target / "notes.txt").write_text("source", encoding="utf-8")
        link = project / SOURCES_DIR / "shared"
        link.symlink_to(target, target_is_directory=True)
        assert _service(project).detect_orphans() == []

        link.unlink()
        result = _service(project).cleanup(no_clean=False)

        assert result.orphans_removed == ["shared/notes.txt"]
        assert not (project / CONTEXT_DIR / "shared/notes.txt").exists()
        assert (target / "notes.txt").exists()
