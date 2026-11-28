"""Sync flags against a real project directory.

Only the document processor is fake. Assertions observe persisted files, manifest
entries and error logs rather than service call sequences.
"""

import hashlib
from pathlib import Path

import pytest

from nest.core.exceptions import ProcessingError
from nest.core.models import DryRunResult, ProcessingResult, SyncResult
from nest.ui.logger import setup_error_logger
from support.project_builder import build_sync_service


class ScriptedProcessor:
    """Converts PDFs to markdown, failing or raising for configured file names."""

    def __init__(self, fail: dict[str, str] | None = None, crash: dict[str, str] | None = None):
        self.fail = fail or {}
        self.crash = crash or {}
        self.attempted: list[str] = []

    def process(self, source: Path, output: Path) -> ProcessingResult:
        self.attempted.append(source.name)
        if source.name in self.crash:
            raise RuntimeError(self.crash[source.name])
        if source.name in self.fail:
            return ProcessingResult(
                source_path=source, status="failed", error=self.fail[source.name]
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(f"Converted {source.name}")
        return ProcessingResult(source_path=source, status="success", output_path=output)


def _snapshot(project: Path) -> dict[str, str]:
    """Relative path -> content hash for every file in the project."""
    return {
        path.relative_to(project).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }


def _project_with(tmp_path: Path, **sources: str) -> tuple[Path, Path]:
    source_dir = tmp_path / "_nest_sources"
    source_dir.mkdir()
    for name, content in sources.items():
        (source_dir / name).write_text(content)
    return tmp_path, source_dir


def _sync_result(result: object) -> SyncResult:
    assert isinstance(result, SyncResult)
    return result


def _prepared_project(tmp_path: Path) -> tuple[Path, Path]:
    """Synced same/mod/gone, then `gone` removed, `mod` edited and `new` added."""
    project, sources = _project_with(
        tmp_path, **{"same.pdf": "same", "mod.pdf": "v1", "gone.pdf": "gone"}
    )
    build_sync_service(project, ScriptedProcessor()).sync()
    (sources / "gone.pdf").unlink()
    (sources / "mod.pdf").write_text("v2")
    (sources / "new.pdf").write_text("new")
    return project, sources


def test_dry_run_previews_every_change_kind_without_touching_the_project(tmp_path: Path) -> None:
    project, _ = _prepared_project(tmp_path)
    before = _snapshot(project)
    processor = ScriptedProcessor()

    result = build_sync_service(project, processor).sync(dry_run=True)

    assert isinstance(result, DryRunResult)
    assert (result.new_count, result.modified_count, result.unchanged_count) == (1, 1, 1)
    assert result.orphan_count == 1
    assert processor.attempted == []
    assert _snapshot(project) == before


def test_force_dry_run_previews_unchanged_file_as_work_without_processing(tmp_path: Path) -> None:
    project, _ = _project_with(tmp_path, **{"a.pdf": "a", "b.pdf": "b"})
    build_sync_service(project, ScriptedProcessor()).sync()
    before = _snapshot(project)
    processor = ScriptedProcessor()

    plain = build_sync_service(project, processor).sync(dry_run=True)
    forced = build_sync_service(project, processor).sync(dry_run=True, force=True)

    assert isinstance(plain, DryRunResult)
    assert isinstance(forced, DryRunResult)
    assert (plain.modified_count, plain.unchanged_count) == (0, 2)
    assert (forced.modified_count, forced.unchanged_count) == (2, 0)
    assert processor.attempted == []
    assert _snapshot(project) == before


def test_force_reprocesses_unchanged_files(tmp_path: Path) -> None:
    project, _ = _project_with(tmp_path, **{"a.pdf": "a"})
    build_sync_service(project, ScriptedProcessor()).sync()
    output = project / "_nest_context" / "a.md"
    output.write_text("tampered")
    processor = ScriptedProcessor()

    _sync_result(build_sync_service(project, processor).sync())
    assert output.read_text() == "tampered"
    forced = _sync_result(build_sync_service(project, processor).sync(force=True))

    assert processor.attempted == ["a.pdf"]
    assert forced.processed_count == 1
    assert output.read_text() == "Converted a.pdf"


def test_no_clean_detects_orphan_but_keeps_output_and_manifest_entry(tmp_path: Path) -> None:
    project, sources = _project_with(tmp_path, **{"keep.pdf": "k", "gone.pdf": "g"})
    build_sync_service(project, ScriptedProcessor()).sync()
    (sources / "gone.pdf").unlink()

    result = _sync_result(build_sync_service(project, ScriptedProcessor()).sync(no_clean=True))

    assert result.orphans_detected == 1
    assert result.orphans_removed == 0
    assert (project / "_nest_context" / "gone.md").exists()
    assert "gone.pdf" in (project / ".nest" / "manifest.json").read_text()

    cleaned = _sync_result(build_sync_service(project, ScriptedProcessor()).sync())
    assert cleaned.orphans_removed == 1
    assert not (project / "_nest_context" / "gone.md").exists()
    assert "gone.pdf" not in (project / ".nest" / "manifest.json").read_text()


def test_skip_mode_records_failure_and_converts_later_documents(tmp_path: Path) -> None:
    project, _ = _project_with(tmp_path, **{"a_fail.pdf": "x", "b_ok.pdf": "y"})
    processor = ScriptedProcessor(fail={"a_fail.pdf": "Corrupted"})

    result = _sync_result(build_sync_service(project, processor).sync(on_error="skip"))

    assert processor.attempted == ["a_fail.pdf", "b_ok.pdf"]
    assert (result.processed_count, result.failed_count) == (1, 1)
    assert (project / "_nest_context" / "b_ok.md").read_text() == "Converted b_ok.pdf"
    manifest = (project / ".nest" / "manifest.json").read_text()
    assert '"status": "failed"' in manifest
    assert "Corrupted" in manifest


def test_fail_mode_aborts_before_later_documents(tmp_path: Path) -> None:
    project, _ = _project_with(tmp_path, **{"a_fail.pdf": "x", "b_ok.pdf": "y"})
    processor = ScriptedProcessor(fail={"a_fail.pdf": "Corrupted"})

    with pytest.raises(ProcessingError):
        build_sync_service(project, processor).sync(on_error="fail")

    assert processor.attempted == ["a_fail.pdf"]
    assert not (project / "_nest_context" / "b_ok.md").exists()


@pytest.mark.parametrize(
    ("processor", "expected_reason"),
    [
        (ScriptedProcessor(fail={"bad.pdf": "Password protected"}), "Password protected"),
        (ScriptedProcessor(crash={"bad.pdf": "Docling crashed"}), "Docling crashed"),
    ],
    ids=["returned-failure", "raised-exception"],
)
def test_failed_documents_are_logged_with_source_reason_and_service(
    tmp_path: Path, processor: ScriptedProcessor, expected_reason: str
) -> None:
    project, _ = _project_with(tmp_path, **{"bad.pdf": "x"})
    log_file = project / ".nest" / "errors.log"
    log_file.parent.mkdir()
    error_logger = setup_error_logger(log_file, service_name="sync")

    result = _sync_result(
        build_sync_service(project, processor, error_logger).sync(on_error="skip")
    )

    assert result.failed_count == 1
    content = log_file.read_text()
    assert "bad.pdf" in content
    assert expected_reason in content
    assert "[sync]" in content
