"""`nest config llm` against a real home directory and shell RC file.

HOME and USERPROFILE point at a temporary directory and SHELL selects zsh, so the
real shell detection and RC path resolution run on every platform.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from nest.cli.main import app

runner = CliRunner()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    return home


def test_config_llm_help_lists_remove_option() -> None:
    result = runner.invoke(app, ["config", "llm", "--help"])

    assert result.exit_code == 0
    assert "--remove" in result.output


def test_config_llm_adds_reconfigures_and_removes_while_preserving_other_rc_content(
    home: Path,
) -> None:
    rc = home / ".zshrc"
    rc.write_text("export KEEP=1\n", encoding="utf-8")

    added = runner.invoke(
        app,
        ["config", "llm"],
        input="https://myorg.openai.azure.com\nmy-deployment\nazure-key-123\n",
    )

    assert added.exit_code == 0, added.output
    assert "Shell: zsh" in added.output
    assert "Added to ~/.zshrc" in added.output
    assert "azure-key-123" not in added.output
    content = rc.read_text(encoding="utf-8")
    assert content.startswith("export KEEP=1\n")
    assert 'export NEST_LLM_ENDPOINT="https://myorg.openai.azure.com"' in content
    assert 'export NEST_LLM_MODEL="my-deployment"' in content
    assert 'export NEST_LLM_API_KEY="azure-key-123"' in content
    assert "NEST_LLM_PROVIDER" not in content

    reconfigured = runner.invoke(
        app, ["config", "llm"], input="https://api.openai.com/v1\nother-model\nsecond-key-9\n"
    )

    assert reconfigured.exit_code == 0, reconfigured.output
    content = rc.read_text(encoding="utf-8")
    assert content.count("NEST_LLM_API_KEY") == 1
    assert 'export NEST_LLM_MODEL="other-model"' in content
    assert "my-deployment" not in content

    removed = runner.invoke(app, ["config", "llm", "--remove"])

    assert removed.exit_code == 0, removed.output
    assert "LLM configuration removed from ~/.zshrc" in removed.output
    assert rc.read_text(encoding="utf-8") == "export KEEP=1\n"

    again = runner.invoke(app, ["config", "llm", "--remove"])

    assert again.exit_code == 0
    assert "No Nest LLM configuration found" in again.output
    assert rc.read_text(encoding="utf-8") == "export KEEP=1\n"


@pytest.mark.parametrize(
    ("key", "visible"),
    [("abcd", None), ("12345", "2345"), ("sk-env-key-1234", "1234")],
    ids=["four-chars-fully-masked", "five-chars-last-four", "long-key-last-four"],
)
def test_accepting_defaults_keeps_environment_values_and_never_prints_the_key(
    home: Path, monkeypatch: pytest.MonkeyPatch, key: str, visible: str | None
) -> None:
    monkeypatch.setenv("NEST_LLM_ENDPOINT", "https://env.example/v1")
    monkeypatch.setenv("NEST_LLM_MODEL", "env-model")
    monkeypatch.setenv("NEST_LLM_API_KEY", key)

    result = runner.invoke(app, ["config", "llm"], input="\n\n\n")

    assert result.exit_code == 0, result.output
    content = (home / ".zshrc").read_text(encoding="utf-8")
    assert 'export NEST_LLM_ENDPOINT="https://env.example/v1"' in content
    assert 'export NEST_LLM_MODEL="env-model"' in content
    assert f'export NEST_LLM_API_KEY="{key}"' in content
    assert f"[••••{visible or ''}]" in result.output
    assert key not in result.output


def test_unwritable_rc_file_exits_nonzero_naming_the_file(home: Path) -> None:
    (home / ".zshrc").mkdir()

    result = runner.invoke(app, ["config", "llm"], input="https://ep\nm\nk\n")

    assert result.exit_code == 1
    assert "Cannot write to ~/.zshrc" in result.output
