"""ShellRCService against temporary home directories and real RC files."""

from pathlib import Path

import pytest

from nest.services.shell_rc_service import BLOCK_END, BLOCK_START, ShellRCService

_LEGACY_BLOCK = (
    "# --- Nest AI Configuration (managed by `nest config ai`) ---\n"
    'export NEST_AI_ENDPOINT="https://ep"\n'
    'export NEST_AI_MODEL="m"\n'
    'export NEST_AI_API_KEY="sk-old"\n'
    "# --- End Nest AI Configuration ---\n"
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("PROFILE", raising=False)
    return home


@pytest.mark.parametrize(
    ("shell_env", "ps_module_path", "expected"),
    [
        ("/bin/zsh", None, "zsh"),
        ("/usr/bin/bash", None, "bash"),
        ("/usr/local/bin/fish", None, "fish"),
        ("/bin/csh", None, "unknown"),
        (None, None, "unknown"),
        (None, "C:\\Modules", "powershell"),
        ("/bin/zsh", "C:\\Modules", "zsh"),
    ],
    ids=["zsh", "bash", "fish", "csh", "unset", "powershell", "posix-wins-over-powershell"],
)
def test_detect_shell_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    shell_env: str | None,
    ps_module_path: str | None,
    expected: str,
) -> None:
    monkeypatch.delenv("SHELL", raising=False)
    monkeypatch.delenv("PSModulePath", raising=False)
    if shell_env:
        monkeypatch.setenv("SHELL", shell_env)
    if ps_module_path:
        monkeypatch.setenv("PSModulePath", ps_module_path)

    assert ShellRCService().detect_shell() == expected


@pytest.mark.parametrize(
    ("shell", "platform", "relative"),
    [
        ("zsh", "linux", ".zshrc"),
        ("bash", "linux", ".bashrc"),
        ("bash", "darwin", ".bashrc"),
        ("fish", "linux", ".config/fish/config.fish"),
        ("unknown", "linux", ".profile"),
        ("powershell", "win32", "Documents/PowerShell/Microsoft.PowerShell_profile.ps1"),
        ("powershell", "linux", ".config/powershell/Microsoft.PowerShell_profile.ps1"),
    ],
)
def test_resolve_rc_path_per_shell_and_platform(
    home: Path, monkeypatch: pytest.MonkeyPatch, shell: str, platform: str, relative: str
) -> None:
    monkeypatch.setattr("nest.services.shell_rc_service.sys.platform", platform)

    assert ShellRCService().resolve_rc_path(shell) == home / relative


def test_resolve_rc_path_prefers_an_existing_bash_profile_on_macos_and_the_profile_variable(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("nest.services.shell_rc_service.sys.platform", "darwin")
    (home / ".bash_profile").touch()
    assert ShellRCService().resolve_rc_path("bash") == home / ".bash_profile"

    custom = home / "custom" / "profile.ps1"
    monkeypatch.setenv("PROFILE", str(custom))
    assert ShellRCService().resolve_rc_path("powershell") == custom


@pytest.mark.parametrize(
    ("shell", "lines"),
    [
        (
            "zsh",
            [
                'export NEST_LLM_ENDPOINT="https://api.openai.com/v1"',
                'export NEST_LLM_MODEL="gpt-4o-mini"',
                'export NEST_LLM_API_KEY="sk-test"',
            ],
        ),
        (
            "bash",
            [
                'export NEST_LLM_ENDPOINT="https://api.openai.com/v1"',
                'export NEST_LLM_MODEL="gpt-4o-mini"',
                'export NEST_LLM_API_KEY="sk-test"',
            ],
        ),
        (
            "fish",
            [
                'set -gx NEST_LLM_ENDPOINT "https://api.openai.com/v1"',
                'set -gx NEST_LLM_MODEL "gpt-4o-mini"',
                'set -gx NEST_LLM_API_KEY "sk-test"',
            ],
        ),
        (
            "powershell",
            [
                "$Env:NEST_LLM_ENDPOINT = 'https://api.openai.com/v1'",
                "$Env:NEST_LLM_MODEL = 'gpt-4o-mini'",
                "$Env:NEST_LLM_API_KEY = 'sk-test'",
            ],
        ),
    ],
)
def test_written_block_uses_each_shells_syntax_between_sentinels(
    tmp_path: Path, shell: str, lines: list[str]
) -> None:
    rc = tmp_path / "nested" / "rc"

    ShellRCService().write_config(rc, "https://api.openai.com/v1", "gpt-4o-mini", "sk-test", shell)

    assert rc.read_text(encoding="utf-8") == "\n".join([BLOCK_START, *lines, BLOCK_END]) + "\n"


@pytest.mark.parametrize(
    ("shell", "secret", "expected"),
    [
        ("bash", 'a"b', 'export NEST_LLM_API_KEY="a\\"b"'),
        ("bash", "a\\b", 'export NEST_LLM_API_KEY="a\\\\b"'),
        ("bash", "a`b", 'export NEST_LLM_API_KEY="a\\`b"'),
        ("bash", "a$b", 'export NEST_LLM_API_KEY="a\\$b"'),
        ("fish", 'a"b', 'set -gx NEST_LLM_API_KEY "a\\"b"'),
        ("powershell", "a'b", "$Env:NEST_LLM_API_KEY = 'a''b'"),
        ("powershell", "a$b\\c", "$Env:NEST_LLM_API_KEY = 'a$b\\c'"),
    ],
)
def test_secrets_are_escaped_for_the_target_shell(
    tmp_path: Path, shell: str, secret: str, expected: str
) -> None:
    rc = tmp_path / "rc"

    ShellRCService().write_config(rc, "https://ep", "m", secret, shell)

    assert expected in rc.read_text(encoding="utf-8").splitlines()


def test_write_config_appends_replaces_in_place_and_is_idempotent(tmp_path: Path) -> None:
    rc = tmp_path / ".bashrc"
    rc.write_text("# before\nexport FOO=bar\n", encoding="utf-8")
    service = ShellRCService()

    service.write_config(rc, "https://ep1", "m1", "sk-old", "bash")
    rc.write_text(rc.read_text(encoding="utf-8") + "# after\nexport BAZ=qux\n", encoding="utf-8")
    service.write_config(rc, "https://ep2", "m2", "sk-new", "bash")
    once = rc.read_text(encoding="utf-8")
    service.write_config(rc, "https://ep2", "m2", "sk-new", "bash")

    assert rc.read_text(encoding="utf-8") == once
    assert once.startswith("# before\nexport FOO=bar\n")
    assert once.endswith("# after\nexport BAZ=qux\n")
    assert once.count(BLOCK_START) == once.count(BLOCK_END) == 1
    assert 'export NEST_LLM_ENDPOINT="https://ep2"' in once
    assert "sk-old" not in once


def test_remove_config_deletes_only_the_block_and_reports_whether_one_existed(
    tmp_path: Path,
) -> None:
    service = ShellRCService()
    rc = tmp_path / ".zshrc"
    block = service.generate_config_block("https://ep", "m", "k", "zsh")
    rc.write_text("export PATH=/usr/bin\n\n" + block + "export EDITOR=vim\n", encoding="utf-8")

    assert service.remove_config(rc) is True
    assert rc.read_text(encoding="utf-8") == "export PATH=/usr/bin\nexport EDITOR=vim\n"
    assert service.remove_config(rc) is False
    assert service.remove_config(tmp_path / "missing") is False


def test_legacy_ai_block_is_replaced_or_removed(tmp_path: Path) -> None:
    replaced = tmp_path / "replaced"
    replaced.write_text("export PATH=/usr/bin\n\n" + _LEGACY_BLOCK, encoding="utf-8")
    removed = tmp_path / "removed"
    removed.write_text("export PATH=/usr/bin\n\n" + _LEGACY_BLOCK + "export EDITOR=vim\n")
    service = ShellRCService()

    service.write_config(replaced, "https://ep", "m", "sk-new", "zsh")
    assert service.remove_config(removed) is True

    content = replaced.read_text(encoding="utf-8")
    assert content.count(BLOCK_START) == 1
    assert "NEST_AI" not in content
    assert 'export NEST_LLM_API_KEY="sk-new"' in content
    assert removed.read_text(encoding="utf-8") == "export PATH=/usr/bin\nexport EDITOR=vim\n"


def test_reversed_markers_are_not_a_block_so_write_appends_and_remove_does_nothing(
    tmp_path: Path,
) -> None:
    rc = tmp_path / ".zshrc"
    corrupted = f"# before\n{BLOCK_END}\nstuff\n{BLOCK_START}\n# after\n"
    rc.write_text(corrupted, encoding="utf-8")
    service = ShellRCService()

    assert service.remove_config(rc) is False
    assert rc.read_text(encoding="utf-8") == corrupted

    service.write_config(rc, "https://ep", "m", "k", "zsh")

    content = rc.read_text(encoding="utf-8")
    assert content.startswith(corrupted)
    assert content.rfind(BLOCK_START) < content.rfind(BLOCK_END)
    assert 'export NEST_LLM_MODEL="m"' in content


def test_unreadable_or_unwritable_rc_paths_raise_os_errors(tmp_path: Path) -> None:
    """A directory where the RC file belongs fails on every platform and for every user."""
    rc = tmp_path / ".zshrc"
    rc.mkdir()
    service = ShellRCService()

    with pytest.raises(OSError, match="Failed to write RC file|Permission denied"):
        service.write_config(rc, "https://ep", "m", "k", "zsh")
    with pytest.raises(OSError, match="Failed to read RC file"):
        service.remove_config(rc)
