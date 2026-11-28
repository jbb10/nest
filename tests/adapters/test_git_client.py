"""Tests for GitClientAdapter against real local repositories and unreachable remotes."""

from __future__ import annotations

import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from nest.adapters.git_client import GitClientAdapter
from nest.core.exceptions import ConfigError


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def tagged_repo(tmp_path: Path) -> Path:
    """Repository with an annotated tag, a lightweight tag and a tag named ``latest``."""
    repo = tmp_path / "remote"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "initial")
    _git(repo, "tag", "-a", "v0.1.0", "-m", "annotated release")
    _git(repo, "tag", "v0.1.1")
    _git(repo, "tag", "latest")
    return repo


@pytest.fixture
def silent_server() -> Iterator[str]:
    """Loopback server that accepts connections and never answers."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield f"http://127.0.0.1:{server.getsockname()[1]}/repo.git"


class TestListTags:
    def test_lists_annotated_and_lightweight_tags_once_each(self, tagged_repo: Path) -> None:
        tags = GitClientAdapter().list_tags(str(tagged_repo))

        assert sorted(tags) == ["latest", "v0.1.0", "v0.1.1"]

    def test_git_plus_prefix_is_stripped_from_the_url(self, tagged_repo: Path) -> None:
        tags = GitClientAdapter().list_tags(f"git+{tagged_repo.as_uri()}")

        assert sorted(tags) == ["latest", "v0.1.0", "v0.1.1"]

    def test_repository_without_tags_returns_an_empty_list(self, tmp_path: Path) -> None:
        repo = tmp_path / "untagged"
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "initial")

        assert GitClientAdapter().list_tags(str(repo)) == []


class TestFailures:
    def test_unreachable_repository_is_a_config_error(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="Cannot reach update server"):
            GitClientAdapter().list_tags(str(tmp_path / "does-not-exist"))

    def test_missing_git_executable_is_a_config_error(
        self, tagged_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        empty_path = tmp_path / "empty-path"
        empty_path.mkdir()
        monkeypatch.setenv("PATH", str(empty_path))

        with pytest.raises(ConfigError, match="Cannot reach update server"):
            GitClientAdapter().list_tags(str(tagged_repo))

    def test_unresponsive_remote_times_out_as_a_config_error(self, silent_server: str) -> None:
        with pytest.raises(ConfigError, match="Cannot reach update server"):
            GitClientAdapter(timeout=1).list_tags(silent_server)
