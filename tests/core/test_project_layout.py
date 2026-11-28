"""Tests for project layout detection."""

from pathlib import Path

import pytest

from nest.core.paths import AGENT_DIR, AGENT_FILES
from nest.core.project_layout import detect_project


def test_empty_directory_is_not_a_project(tmp_path: Path) -> None:
    layout = detect_project(tmp_path)

    assert not layout.is_nest_project
    assert not layout.initialized
    assert not layout.manifest
    assert not layout.legacy_manifest
    assert not layout.sources_dir
    assert not layout.context_dir
    assert not layout.meta_dir
    assert not layout.agent_files_present
    assert layout.missing_agent_files == tuple(AGENT_FILES)


def test_manifest_marks_project_initialized(tmp_path: Path) -> None:
    (tmp_path / ".nest").mkdir()
    (tmp_path / ".nest" / "manifest.json").write_text("{}")

    layout = detect_project(tmp_path)

    assert layout.initialized
    assert layout.is_nest_project
    assert layout.meta_dir


def test_legacy_project_is_a_project_but_not_initialized(tmp_path: Path) -> None:
    (tmp_path / ".nest_manifest.json").write_text("{}")

    layout = detect_project(tmp_path)

    assert layout.legacy_manifest
    assert layout.is_nest_project
    assert not layout.initialized


@pytest.mark.parametrize(
    ("marker", "attribute"),
    [("_nest_sources", "sources_dir"), ("_nest_context", "context_dir")],
)
def test_a_single_folder_makes_a_partial_project(
    tmp_path: Path, marker: str, attribute: str
) -> None:
    (tmp_path / marker).mkdir()

    layout = detect_project(tmp_path)

    assert getattr(layout, attribute)
    assert layout.is_nest_project
    assert not layout.initialized


def test_a_file_named_like_a_folder_marker_does_not_count(tmp_path: Path) -> None:
    (tmp_path / "_nest_sources").write_text("not a directory")

    layout = detect_project(tmp_path)

    assert not layout.sources_dir
    assert not layout.is_nest_project


def test_reports_individual_missing_agent_files(tmp_path: Path) -> None:
    agent_dir = tmp_path / AGENT_DIR
    agent_dir.mkdir(parents=True)
    for name in AGENT_FILES[1:]:
        (agent_dir / name).write_text("x")

    layout = detect_project(tmp_path)

    assert layout.missing_agent_files == (AGENT_FILES[0],)
    assert not layout.agent_files_present
    assert layout.is_nest_project is False


def test_complete_agent_files_alone_make_a_project(tmp_path: Path) -> None:
    agent_dir = tmp_path / AGENT_DIR
    agent_dir.mkdir(parents=True)
    for name in AGENT_FILES:
        (agent_dir / name).write_text("x")

    layout = detect_project(tmp_path)

    assert layout.agent_files_present
    assert layout.missing_agent_files == ()
    assert layout.is_nest_project
    assert not layout.initialized
