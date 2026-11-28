"""ManifestService tests against a real manifest file under a temporary project."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nest import __version__
from nest.adapters.manifest import ManifestAdapter
from nest.services.manifest_service import ManifestService


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "_nest_sources").mkdir()
    (tmp_path / "_nest_context").mkdir()
    ManifestAdapter().create(tmp_path)
    return tmp_path


def _service(project: Path) -> ManifestService:
    return ManifestService(
        manifest=ManifestAdapter(),
        project_root=project,
        raw_inbox=project / "_nest_sources",
        output_dir=project / "_nest_context",
    )


def _source(project: Path, relative: str) -> Path:
    return project / "_nest_sources" / relative


def _output(project: Path, relative: str) -> Path:
    return project / "_nest_context" / relative


def test_commit_persists_success_failure_and_skipped_entries_under_portable_keys(
    project: Path,
) -> None:
    service = _service(project)
    before = datetime.now(UTC)

    returned = service.record_success(
        _source(project, "contracts/2024/alpha.pdf"),
        "hash-a",
        _output(project, "contracts/2024/alpha.md"),
    )
    service.record_failure(_source(project, "broken.pdf"), "hash-b", "conversion exploded")
    service.record_skipped(_source(project, "dup/report.docx"), "hash-c", "output collision")
    service.commit()

    manifest = ManifestAdapter().load(project)
    assert set(manifest.files) == {"contracts/2024/alpha.pdf", "broken.pdf", "dup/report.docx"}
    success = manifest.files["contracts/2024/alpha.pdf"]
    assert (success.status, success.sha256, success.output) == (
        "success",
        "hash-a",
        "contracts/2024/alpha.md",
    )
    assert before <= success.processed_at <= datetime.now(UTC)
    assert returned.output == success.output
    failure = manifest.files["broken.pdf"]
    assert (failure.status, failure.sha256, failure.output, failure.error) == (
        "failed",
        "hash-b",
        "",
        "conversion exploded",
    )
    skipped = manifest.files["dup/report.docx"]
    assert (skipped.status, skipped.output, skipped.error) == ("skipped", "", "output collision")


def test_commit_stamps_version_and_time_and_keeps_unrelated_entries(project: Path) -> None:
    first = _service(project)
    first.record_success(_source(project, "keep.pdf"), "keep-hash", _output(project, "keep.md"))
    first.record_success(_source(project, "doc.pdf"), "old-hash", _output(project, "doc.md"))
    first.commit()
    kept = ManifestAdapter().load(project).files["keep.pdf"]
    before = datetime.now(UTC)

    second = _service(project)
    second.record_success(_source(project, "doc.pdf"), "new-hash", _output(project, "doc.md"))
    second.commit()

    manifest = ManifestAdapter().load(project)
    assert manifest.files["doc.pdf"].sha256 == "new-hash"
    assert manifest.files["keep.pdf"] == kept
    assert len(manifest.files) == 2
    assert manifest.last_sync is not None
    assert before <= manifest.last_sync <= datetime.now(UTC)
    assert manifest.nest_version == __version__


def test_commit_does_not_replay_entries_on_a_later_commit(project: Path) -> None:
    service = _service(project)
    service.record_success(_source(project, "doc.pdf"), "hash", _output(project, "doc.md"))
    service.commit()
    (project / ".nest" / "manifest.json").unlink()
    ManifestAdapter().create(project)

    service.commit()

    assert ManifestAdapter().load(project).files == {}


def test_commit_creates_a_missing_manifest(tmp_path: Path) -> None:
    (tmp_path / "_nest_sources").mkdir()
    (tmp_path / "_nest_context").mkdir()
    service = _service(tmp_path)
    service.record_failure(_source(tmp_path, "doc.pdf"), "hash", "boom")

    service.commit()

    manifest = ManifestAdapter().load(tmp_path)
    assert manifest.files["doc.pdf"].status == "failed"
    assert manifest.last_sync is not None
