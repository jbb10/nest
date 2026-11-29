"""AgentMigrationService tests on real agent files under a temporary project."""

from pathlib import Path

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.agents.vscode_writer import VSCodeAgentWriter
from nest.core.paths import AGENT_DIR
from nest.services.agent_migration_service import AgentMigrationService

COORDINATOR = "nest.agent.md"
RESEARCHER = "nest-master-researcher.agent.md"
SYNTHESIZER = "nest-master-synthesizer.agent.md"
PLANNER = "nest-master-planner.agent.md"


class FailingSecondWrite(FileSystemAdapter):
    """Filesystem whose second write fails, as when a disk fills mid-migration."""

    def __init__(self) -> None:
        self.writes = 0

    def write_text(self, path: Path, content: str) -> None:
        self.writes += 1
        if self.writes == 2:
            raise OSError("disk full")
        super().write_text(path, content)


@pytest.fixture
def writer() -> VSCodeAgentWriter:
    return VSCodeAgentWriter(FileSystemAdapter())


@pytest.fixture
def project(tmp_path: Path, writer: VSCodeAgentWriter) -> Path:
    """A project with a manifest and all agent files current."""
    ManifestAdapter().create(tmp_path)
    writer.generate_all(tmp_path / AGENT_DIR)
    return tmp_path


def _service(writer: VSCodeAgentWriter, filesystem: FileSystemAdapter | None = None):
    return AgentMigrationService(
        agent_writer=writer,
        filesystem=filesystem or FileSystemAdapter(),
        manifest=ManifestAdapter(),
    )


def test_current_agent_files_need_no_migration(project: Path, writer: VSCodeAgentWriter) -> None:
    result = _service(writer).check_migration_needed(project)

    assert result.migration_needed is False
    assert result.message == "All agent files are up to date"


def test_check_reports_outdated_and_missing_files_separately(
    project: Path, writer: VSCodeAgentWriter
) -> None:
    agents = project / AGENT_DIR
    (agents / COORDINATOR).write_text("old-content")
    (agents / RESEARCHER).unlink()
    (agents / SYNTHESIZER).unlink()

    result = _service(writer).check_migration_needed(project)

    assert result.migration_needed is True
    assert result.agent_file_missing is True
    assert result.outdated_files == [COORDINATOR]
    assert sorted(result.missing_files) == [RESEARCHER, SYNTHESIZER]
    assert "1 outdated" in result.message
    assert "2 missing" in result.message


def test_a_legacy_project_with_one_old_coordinator_needs_every_other_file(
    tmp_path: Path, writer: VSCodeAgentWriter
) -> None:
    ManifestAdapter().create(tmp_path)
    (tmp_path / AGENT_DIR).mkdir(parents=True)
    (tmp_path / AGENT_DIR / COORDINATOR).write_text("old-generalist-content")

    result = _service(writer).check_migration_needed(tmp_path)

    assert result.outdated_files == [COORDINATOR]
    assert sorted(result.missing_files) == [PLANNER, RESEARCHER, SYNTHESIZER]


def test_check_is_skipped_without_a_readable_manifest(
    tmp_path: Path, writer: VSCodeAgentWriter
) -> None:
    missing = _service(writer).check_migration_needed(tmp_path)
    ManifestAdapter().create(tmp_path)
    (tmp_path / ".nest" / "manifest.json").write_text("{broken", encoding="utf-8")
    corrupt = _service(writer).check_migration_needed(tmp_path)

    assert (missing.skipped, missing.migration_needed) == (True, False)
    assert missing.message == "Not a Nest project — skipping agent check"
    assert (corrupt.skipped, corrupt.migration_needed) == (True, False)
    assert "corrupt" in corrupt.message.lower()


def test_check_is_skipped_when_an_agent_file_cannot_be_read(
    project: Path, writer: VSCodeAgentWriter
) -> None:
    agent_dir = project / AGENT_DIR
    (agent_dir / COORDINATOR).unlink()
    (agent_dir / COORDINATOR).mkdir()

    result = _service(writer).check_migration_needed(project)

    assert (result.skipped, result.migration_needed) == (True, False)
    assert "cannot read agent files" in result.message.lower()


def test_migration_rewrites_only_changed_files_and_creates_missing_ones(
    project: Path, writer: VSCodeAgentWriter
) -> None:
    agents = project / AGENT_DIR
    (agents / COORDINATOR).write_text("old-1")
    (agents / PLANNER).unlink()
    untouched = agents / RESEARCHER
    untouched_mtime = untouched.stat().st_mtime_ns

    result = _service(writer).execute_migration(project)

    assert result.success is True
    assert result.files_replaced == [COORDINATOR]
    assert result.files_created == [PLANNER]
    rendered = writer.render_all()
    assert all(
        (agents / name).read_text(encoding="utf-8") == text for name, text in rendered.items()
    )
    assert untouched.stat().st_mtime_ns == untouched_mtime
    assert sorted(p.name for p in agents.iterdir()) == sorted(rendered)
    assert _service(writer).check_migration_needed(project).migration_needed is False


def test_migration_creates_the_agent_directory_and_every_file(
    tmp_path: Path, writer: VSCodeAgentWriter
) -> None:
    ManifestAdapter().create(tmp_path)

    result = _service(writer).execute_migration(tmp_path)

    assert result.success is True
    assert result.files_replaced == []
    assert sorted(result.files_created) == sorted(writer.render_all())
    assert (tmp_path / AGENT_DIR / COORDINATOR).is_file()


def test_migration_reports_the_first_write_when_the_second_fails(
    tmp_path: Path, writer: VSCodeAgentWriter
) -> None:
    ManifestAdapter().create(tmp_path)

    result = _service(writer, FailingSecondWrite()).execute_migration(tmp_path)

    assert result.success is False
    assert "disk full" in (result.error or "")
    first_written = list(writer.render_all())[0]
    assert result.files_created == [first_written]
    assert [p.name for p in (tmp_path / AGENT_DIR).iterdir()] == [first_written]


def test_migration_refuses_a_missing_or_corrupt_manifest(
    tmp_path: Path, writer: VSCodeAgentWriter
) -> None:
    missing = _service(writer).execute_migration(tmp_path)
    ManifestAdapter().create(tmp_path)
    (tmp_path / ".nest" / "manifest.json").write_text("{broken", encoding="utf-8")
    corrupt = _service(writer).execute_migration(tmp_path)

    assert missing.success is False
    assert "manifest" in (missing.error or "").lower()
    assert corrupt.success is False
    assert "manifest" in (corrupt.error or "").lower()
    assert not (tmp_path / AGENT_DIR).exists()
