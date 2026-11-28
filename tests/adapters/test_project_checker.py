"""Tests for ProjectChecker: each question maps to the matching layout marker."""

from pathlib import Path

import pytest

from nest.adapters.project_checker import ProjectChecker
from nest.core.exceptions import ManifestError
from nest.core.paths import AGENT_DIR, AGENT_FILES


def test_each_question_reads_its_own_marker(tmp_path: Path) -> None:
    """One asymmetric project: sources exist, context does not, one agent file missing."""
    (tmp_path / "_nest_sources").mkdir()
    (tmp_path / ".nest").mkdir()
    (tmp_path / ".nest" / "manifest.json").write_text(
        '{"nest_version": "1.0.0", "project_name": "test"}'
    )
    (tmp_path / ".nest_manifest.json").write_text("{}")
    agent_dir = tmp_path / AGENT_DIR
    agent_dir.mkdir(parents=True)
    for name in AGENT_FILES[1:]:
        (agent_dir / name).write_text("x")
    checker = ProjectChecker()

    assert checker.source_folder_exists(tmp_path) is True
    assert checker.context_folder_exists(tmp_path) is False
    assert checker.meta_folder_exists(tmp_path) is True
    assert checker.manifest_exists(tmp_path) is True
    assert checker.has_legacy_layout(tmp_path) is True
    assert checker.agent_file_exists(tmp_path) is False
    assert checker.missing_agent_files(tmp_path) == [AGENT_FILES[0]]
    assert checker.load_manifest(tmp_path).nest_version == "1.0.0"


def test_load_manifest_rejects_invalid_json(tmp_path: Path) -> None:
    (tmp_path / ".nest").mkdir()
    (tmp_path / ".nest" / "manifest.json").write_text("{invalid json")

    with pytest.raises(ManifestError):
        ProjectChecker().load_manifest(tmp_path)
