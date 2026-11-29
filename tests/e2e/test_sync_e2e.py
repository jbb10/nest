"""E2E tests for the sync command.

Tests run actual CLI commands via subprocess with real file I/O
and real Docling processing.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import run_cli, skip_without_docling


@pytest.mark.e2e
@skip_without_docling
class TestSyncE2E:
    """Native four-format preparation journey (real Docling, real CLI process)."""

    def test_sync_prepares_four_formats_then_skips_everything_when_unchanged(
        self, sample_documents: Path
    ) -> None:
        """Status -> sync -> status -> sync with source content, layout and idempotence checks."""
        project_dir = sample_documents
        manifest_path = project_dir / ".nest" / "manifest.json"
        context = project_dir / "_nest_context"

        pending = run_cli(["status"], cwd=project_dir)
        assert pending.exit_code == 0, pending.stdout
        assert "New: 4" in pending.stdout, pending.stdout
        assert "Run `nest sync` to process 4 pending files" in pending.stdout

        first = run_cli(["sync"], cwd=project_dir)
        assert first.exit_code == 0, f"Sync failed: {first.stderr}\n{first.stdout}"
        assert "Processed: 4" in first.stdout, first.stdout

        # Output mirrors the source layout and carries each document's own content.
        sentinels = {
            "reports/quarterly.md": "Quarterly Report Q4 2025",
            "reports/summary.md": "Summary Document",
            "presentations/deck.md": "Key Metrics",
            "presentations/data.md": "North America",
        }
        for relative, sentinel in sentinels.items():
            assert sentinel in (context / relative).read_text(encoding="utf-8"), relative
        sheet = (context / "presentations" / "data.md").read_text(encoding="utf-8")
        assert any("North America" in row and "11900" in row for row in sheet.splitlines()), sheet

        manifest = json.loads(manifest_path.read_text())
        assert set(manifest["files"]) == {
            "reports/quarterly.pdf",
            "reports/summary.docx",
            "presentations/deck.pptx",
            "presentations/data.xlsx",
        }
        assert {entry["status"] for entry in manifest["files"].values()} == {"success"}

        up_to_date = run_cli(["status"], cwd=project_dir)
        assert up_to_date.exit_code == 0, up_to_date.stdout
        assert "All files up to date" in up_to_date.stdout, up_to_date.stdout

        outputs = {relative: (context / relative) for relative in sentinels}
        before = {
            relative: (path.read_bytes(), path.stat().st_mtime_ns)
            for relative, path in outputs.items()
        }
        hashes_before = {key: entry["sha256"] for key, entry in manifest["files"].items()}

        second = run_cli(["sync"], cwd=project_dir)

        assert second.exit_code == 0, f"Second sync failed: {second.stderr}\n{second.stdout}"
        assert "Processed: 0" in second.stdout, second.stdout
        assert "Skipped:   4" in second.stdout, second.stdout
        after = {
            relative: (path.read_bytes(), path.stat().st_mtime_ns)
            for relative, path in outputs.items()
        }
        assert after == before
        hashes_after = {
            key: entry["sha256"]
            for key, entry in json.loads(manifest_path.read_text())["files"].items()
        }
        assert hashes_after == hashes_before


def _link_dir(link: Path, target: Path, kind: str) -> None:
    if kind == "junction":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.e2e
class TestSyncLinkedFoldersE2E:
    """Folders linked into _nest_sources/ are synced like regular folders."""

    @pytest.fixture(
        params=[
            "symlink",
            pytest.param(
                "junction",
                marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows only"),
            ),
        ]
    )
    def link_kind(self, request: pytest.FixtureRequest) -> str:
        return request.param

    @pytest.fixture
    def shared(self, initialized_project: Path) -> Path:
        shared = initialized_project.parent / f"{initialized_project.name}-shared"
        (shared / "team").mkdir(parents=True)
        (shared / "team" / "notes.txt").write_text("linked notes")
        return shared

    def test_linked_folder_lifecycle(
        self, initialized_project: Path, shared: Path, link_kind: str
    ) -> None:
        """Status, prepare, target offline, reconnect, unlink and cleanup; target survives."""
        project_dir = initialized_project
        link = project_dir / "_nest_sources" / "shared"
        output = project_dir / "_nest_context" / "shared" / "team" / "notes.txt"
        _link_dir(link, shared, link_kind)

        status = run_cli(["status"], cwd=project_dir)
        assert status.exit_code == 0, status.stdout
        assert "New: 1" in status.stdout, status.stdout

        result = run_cli(["sync", "--no-llm"], cwd=project_dir)
        assert result.exit_code == 0, f"Sync failed: {result.stderr}\n{result.stdout}"
        assert output.read_text() == "linked notes"
        manifest = json.loads((project_dir / ".nest" / "manifest.json").read_text())
        assert manifest["files"]["shared/team/notes.txt"]["status"] == "success"
        index_content = (project_dir / ".nest" / "00_MASTER_INDEX.md").read_text()
        assert "shared/team/notes.txt" in index_content

        offline = shared.with_name(shared.name + "-offline")
        shared.rename(offline)
        result = run_cli(["sync", "--no-llm"], cwd=project_dir)
        assert result.exit_code == 0, result.stdout
        assert output.exists(), "Output deleted while linked folder was offline"

        offline.rename(shared)
        result = run_cli(["sync", "--no-llm"], cwd=project_dir)
        assert result.exit_code == 0, result.stdout
        assert "processed: 0" in result.stdout.lower(), result.stdout
        assert output.read_text() == "linked notes"

        if link_kind == "junction":
            link.rmdir()
        else:
            link.unlink()
        result = run_cli(["sync", "--no-llm"], cwd=project_dir)
        assert result.exit_code == 0, result.stdout
        assert not output.exists()
        assert (shared / "team" / "notes.txt").read_text() == "linked notes", (
            "Link target must never be touched"
        )

    # Below the suite default on purpose: this test exists to detect a hang,
    # so it must fail fast rather than burn the full budget.
    @pytest.mark.timeout(120)
    def test_link_loop_does_not_hang_sync(
        self, initialized_project: Path, shared: Path, link_kind: str
    ) -> None:
        project_dir = initialized_project
        _link_dir(project_dir / "_nest_sources" / "shared", shared, link_kind)
        _link_dir(shared / "team" / "loop", shared, link_kind)

        result = run_cli(["sync", "--no-llm"], cwd=project_dir)

        assert result.exit_code == 0, result.stdout
        assert (project_dir / "_nest_context" / "shared" / "team" / "notes.txt").exists()
        assert not (project_dir / "_nest_context" / "shared" / "team" / "loop").exists()
