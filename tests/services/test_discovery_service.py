"""DiscoveryService tests on real project files with a manifest written by ManifestService.

Writing the manifest through ManifestService and reading it through
DiscoveryService also guards the manifest key format shared by both.
"""

import hashlib
from pathlib import Path

import pytest

from nest.adapters.file_discovery import FileDiscoveryAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.core.models import DiscoveredFile
from nest.services.discovery_service import DiscoveryService
from nest.services.manifest_service import ManifestService


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "_nest_sources").mkdir()
    (tmp_path / "_nest_context").mkdir()
    ManifestAdapter().create(tmp_path)
    return tmp_path


def _write(project: Path, relative: str, content: bytes) -> Path:
    path = project / "_nest_sources" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _record(project: Path, relative: str, checksum: str, *, failed: bool = False) -> None:
    sources = project / "_nest_sources"
    service = ManifestService(ManifestAdapter(), project, sources, project / "_nest_context")
    if failed:
        service.record_failure(sources / relative, checksum, "boom")
    else:
        output = project / "_nest_context" / Path(relative).with_suffix(".md")
        service.record_success(sources / relative, checksum, output)
    service.commit()


def _discover(project: Path, *, force: bool = False):
    return DiscoveryService(FileDiscoveryAdapter(), ManifestAdapter()).discover_changes(
        project, force=force
    )


def _names(files: list[DiscoveredFile], project: Path) -> list[str]:
    return sorted(f.path.relative_to(project / "_nest_sources").as_posix() for f in files)


def test_a_mixed_batch_is_classified_against_the_manifest(project: Path) -> None:
    same = b"unchanged nested"
    _write(project, "reports/2024/unchanged.pdf", same)
    _record(project, "reports/2024/unchanged.pdf", _checksum(same))
    _write(project, "changed.docx", b"edited since")
    _record(project, "changed.docx", _checksum(b"as processed"))
    _write(project, "retry.pptx", b"failed before")
    _record(project, "retry.pptx", _checksum(b"failed before"), failed=True)
    for name in ("new.txt", "notes/new.md", "config/new.yaml", "my report.final.pdf"):
        _write(project, name, b"new")
    _write(project, "diagram.svg", b"<svg/>")
    _write(project, ".hidden.pdf", b"hidden")

    result = _discover(project)

    assert _names(result.new_files, project) == [
        "config/new.yaml",
        "my report.final.pdf",
        "new.txt",
        "notes/new.md",
    ]
    assert _names(result.modified_files, project) == ["changed.docx", "retry.pptx"]
    assert _names(result.unchanged_files, project) == ["reports/2024/unchanged.pdf"]
    assert {f.checksum for f in result.unchanged_files} == {_checksum(same)}
    assert result.total_count == 7


def test_discovery_without_a_manifest_reports_everything_as_new(tmp_path: Path) -> None:
    (tmp_path / "_nest_sources").mkdir()
    _write(tmp_path, "a.pdf", b"a")

    result = DiscoveryService(FileDiscoveryAdapter(), ManifestAdapter()).discover_changes(tmp_path)

    assert _names(result.new_files, tmp_path) == ["a.pdf"]
    assert result.modified_files == []
    assert result.unchanged_files == []


def test_an_empty_sources_folder_discovers_nothing(project: Path) -> None:
    assert _discover(project).total_count == 0


def test_force_reprocesses_recorded_files_and_keeps_new_ones_new(project: Path) -> None:
    content = b"recorded"
    _write(project, "recorded.pdf", content)
    _record(project, "recorded.pdf", _checksum(content))
    _write(project, "fresh.pdf", b"fresh")

    result = _discover(project, force=True)

    assert _names(result.modified_files, project) == ["recorded.pdf"]
    assert _names(result.new_files, project) == ["fresh.pdf"]
    assert result.unchanged_files == []


def test_a_file_that_disappears_during_discovery_is_skipped(project: Path) -> None:
    readable = _write(project, "readable.pdf", b"ok")

    class ListsVanishedFile:
        def discover(self, directory: Path, extensions: set[str]) -> list[Path]:
            return [directory / "vanished.pdf", readable]

    result = DiscoveryService(ListsVanishedFile(), ManifestAdapter()).discover_changes(project)

    assert _names(result.new_files, project) == ["readable.pdf"]
    assert result.total_count == 1
