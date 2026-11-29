"""`nest update` through the real parser, user config and project files.

Only tag lookup and the installer are substituted, at the composition root. The
user configuration directory is redirected by ``tests/conftest.py`` and the project
passed with ``--dir`` is distinct from the working directory.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nest import __version__
from nest.adapters.manifest import ManifestAdapter
from nest.adapters.user_config import UserConfigAdapter
from nest.cli import update_cmd
from nest.cli.main import app
from nest.core.models import InstallConfig, UserConfig

runner = CliRunner()
SOURCE = "git+https://github.com/jbb10/nest"


class FakeRemote:
    """Stands in for the Git remote and for the `uv tool install` subprocess."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tags: list[str] = ["v0.9.0", "v1.0.0", "v2.0.0"]
        self.tag_error: Exception | None = None
        self.install_error: Exception | None = None
        self.listed: list[str] = []
        self.installs: list[list[str]] = []
        remote = self

        class Git:
            def list_tags(self, remote_url: str) -> list[str]:
                remote.listed.append(remote_url)
                if remote.tag_error is not None:
                    raise remote.tag_error
                return remote.tags

        class Runner:
            def run(
                self, args: list[str], *, timeout: int | None = None
            ) -> subprocess.CompletedProcess[str]:
                remote.installs.append(args)
                if remote.install_error is not None:
                    raise remote.install_error
                return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(update_cmd, "GitClientAdapter", Git)
        monkeypatch.setattr(update_cmd, "SubprocessRunnerAdapter", Runner)


def _save_installed(version: str) -> None:
    UserConfigAdapter().save(
        UserConfig(
            install=InstallConfig(
                source=SOURCE,
                installed_version=version,
                installed_at=datetime(2024, 1, 1, tzinfo=UTC),
            )
        )
    )


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> FakeRemote:
    _save_installed("1.0.0")
    return FakeRemote(monkeypatch)


def test_first_run_without_user_config_creates_the_default_and_checks_its_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = FakeRemote(monkeypatch)
    assert UserConfigAdapter().load() is None

    result = runner.invoke(app, ["update", "--check"])

    assert "Created default configuration" in result.output
    config = UserConfigAdapter().load()
    assert config is not None
    assert config.install.source == SOURCE
    assert config.install.installed_version == __version__
    assert remote.listed == [SOURCE]
    assert remote.installs == []


def _installed_version() -> str:
    config = UserConfigAdapter().load()
    assert config is not None
    return config.install.installed_version


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project outside the working directory, with a manifest and no agent files."""
    root = tmp_path / "project"
    root.mkdir()
    ManifestAdapter().create(root)
    return root


@pytest.mark.parametrize(
    ("installed", "exit_code", "message"),
    [("1.0.0", 1, None), ("2.0.0", 0, "Already up to date")],
    ids=["outdated", "current"],
)
def test_check_reports_availability_through_exit_status_without_installing(
    remote: FakeRemote, installed: str, exit_code: int, message: str | None
) -> None:
    config = UserConfigAdapter().load()
    assert config is not None
    UserConfigAdapter().save(
        config.model_copy(
            update={"install": config.install.model_copy(update={"installed_version": installed})}
        )
    )

    result = runner.invoke(app, ["update", "--check"])

    assert result.exit_code == exit_code, result.output
    assert "2.0.0" in result.output
    assert "(installed)" in result.output
    if message:
        assert message in result.output
    assert remote.listed == [SOURCE]
    assert remote.installs == []


def test_update_without_releases_reports_development_version(remote: FakeRemote) -> None:
    remote.tags = ["latest", "docs-update"]

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert "No releases found" in result.output
    assert remote.installs == []


def test_update_reports_unreachable_remote_with_action(remote: FakeRemote) -> None:
    from nest.core.exceptions import ConfigError

    remote.tag_error = ConfigError("Cannot reach update server.")

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 1
    assert "Cannot check for updates" in result.output
    assert "Action:" in result.output
    assert remote.installs == []


def test_declining_the_update_installs_nothing_and_keeps_config(remote: FakeRemote) -> None:
    result = runner.invoke(app, ["update"], input="n\n")

    assert result.exit_code == 0, result.output
    assert "Update cancelled" in result.output
    assert remote.installs == []
    assert _installed_version() == "1.0.0"


def test_update_installs_latest_once_and_persists_config_then_migrates_the_target_project(
    remote: FakeRemote, project: Path, tmp_path: Path
) -> None:
    legacy = project / ".nest_manifest.json"
    legacy.write_text((project / ".nest" / "manifest.json").read_text(encoding="utf-8"))
    (project / ".nest" / "manifest.json").unlink()

    result = runner.invoke(app, ["update", "--dir", str(project)], input="\n")

    assert result.exit_code == 0, result.output
    assert remote.installs == [["uv", "tool", "install", "--force", f"{SOURCE}@v2.0.0"]]
    assert "Updated to version 2.0.0" in result.output
    assert _installed_version() == "2.0.0"
    assert not legacy.exists()
    assert (project / ".nest" / "manifest.json").is_file()
    assert sorted(path.name for path in tmp_path.iterdir() if path.name != "user-config") == [
        "project"
    ]


@pytest.mark.parametrize("answer", ["1.0.0", "v0.9.0"], ids=["bare", "v-prefixed"])
def test_update_installs_an_explicitly_chosen_version_without_v_prefix_doubling(
    remote: FakeRemote, answer: str
) -> None:
    result = runner.invoke(app, ["update"], input=f"{answer}\n")

    assert result.exit_code == 0, result.output
    assert remote.installs[0][-1] == f"{SOURCE}@v{answer.lstrip('v')}"
    assert _installed_version() == answer.lstrip("v")


def test_update_to_unknown_version_fails_without_installing(remote: FakeRemote) -> None:
    result = runner.invoke(app, ["update"], input="9.9.9\n")

    assert result.exit_code == 1
    assert "Update failed" in result.output
    assert "9.9.9" in result.output
    assert remote.installs == []
    assert _installed_version() == "1.0.0"


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CalledProcessError(3, ["uv"]),
        subprocess.TimeoutExpired(["uv"], 120),
    ],
    ids=["nonzero", "timeout"],
)
def test_failed_install_exits_nonzero_with_action_and_keeps_config(
    remote: FakeRemote, failure: Exception
) -> None:
    remote.install_error = failure

    result = runner.invoke(app, ["update"], input="\n")

    assert result.exit_code == 1
    assert "Update failed" in result.output
    assert "uv --version" in result.output
    assert len(remote.installs) == 1
    assert _installed_version() == "1.0.0"


def test_update_offers_to_create_missing_agent_files_and_creates_them_when_accepted(
    remote: FakeRemote, project: Path
) -> None:
    result = runner.invoke(app, ["update", "--dir", str(project)], input="\ny\n")

    assert result.exit_code == 0, result.output
    assert "Agent files need updating" in result.output
    assert "Create" in result.output
    agents = sorted((project / ".github" / "agents").iterdir())
    assert agents
    assert f"{len(agents)} agent files updated" in result.output


def test_agent_migration_after_update_reports_up_to_date_then_replaces_a_stale_file(
    remote: FakeRemote, project: Path
) -> None:
    runner.invoke(app, ["update", "--dir", str(project)], input="\ny\n")
    agents = sorted((project / ".github" / "agents").iterdir())

    _save_installed("1.0.0")
    current = runner.invoke(app, ["update", "--dir", str(project)], input="\n")

    assert current.exit_code == 0, current.output
    assert "All agent files are up to date" in current.output
    assert "Update agent files?" not in current.output

    stale = agents[0]
    stale.write_text("stale template\n", encoding="utf-8")
    _save_installed("1.0.0")
    outdated = runner.invoke(app, ["update", "--dir", str(project)], input="\ny\n")

    assert outdated.exit_code == 0, outdated.output
    assert f"Replace  {stale.name}" in outdated.output
    assert stale.read_text(encoding="utf-8") != "stale template\n"


def test_declining_agent_migration_leaves_project_unchanged(
    remote: FakeRemote, project: Path
) -> None:
    result = runner.invoke(app, ["update", "--dir", str(project)], input="\nn\n")

    assert result.exit_code == 0, result.output
    assert "Keeping existing agent files" in result.output
    assert not (project / ".github").exists()


def test_agent_migration_failure_warns_but_the_update_still_succeeds(
    remote: FakeRemote, project: Path
) -> None:
    (project / ".github").write_text("a file where the agents directory belongs")

    result = runner.invoke(app, ["update", "--dir", str(project)], input="\ny\n")

    assert result.exit_code == 0, result.output
    assert "Updated to version 2.0.0" in result.output
    assert "Agent file update failed" in result.output
    assert _installed_version() == "2.0.0"


def test_update_outside_a_nest_project_skips_migration_silently(
    remote: FakeRemote, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()

    result = runner.invoke(app, ["update", "--dir", str(elsewhere)], input="\n")

    assert result.exit_code == 0, result.output
    assert "agent" not in result.output.lower()
    assert list(elsewhere.iterdir()) == []
