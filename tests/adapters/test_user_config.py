"""Tests for UserConfigAdapter against real TOML files."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nest import __version__
from nest.adapters.user_config import UserConfigAdapter, create_default_config
from nest.core.exceptions import ConfigError
from nest.core.models import InstallConfig, UserConfig

EXTERNAL_TOML = (
    "[install]\n"
    'source = "git+https://github.com/jbb10/nest"\n'
    'installed_version = "0.1.3"\n'
    'installed_at = "2026-02-12T10:30:00+00:00"\n'
)


def _config(source: str, version: str, installed_at: datetime) -> UserConfig:
    return UserConfig(
        install=InstallConfig(source=source, installed_version=version, installed_at=installed_at)
    )


def test_load_reads_externally_written_toml_and_missing_file_is_none(tmp_path: Path) -> None:
    adapter = UserConfigAdapter(config_dir=tmp_path)
    assert adapter.load() is None

    (tmp_path / "config.toml").write_text(EXTERNAL_TOML, encoding="utf-8")
    loaded = adapter.load()

    assert loaded == _config(
        "git+https://github.com/jbb10/nest", "0.1.3", datetime(2026, 2, 12, 10, 30, tzinfo=UTC)
    )


@pytest.mark.parametrize(
    "content",
    ["this is not [valid toml =", '[wrong]\nkey = "value"\n'],
    ids=["malformed-toml", "wrong-schema"],
)
def test_load_rejects_corrupt_config_with_regeneration_guidance(
    tmp_path: Path, content: str
) -> None:
    (tmp_path / "config.toml").write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError) as error:
        UserConfigAdapter(config_dir=tmp_path).load()

    message = str(error.value).lower()
    assert "corrupt" in message
    assert "config.toml" in message
    assert "delete" in message
    assert "re-run" in message


def test_save_creates_missing_directories_and_overwrites_all_fields(tmp_path: Path) -> None:
    adapter = UserConfigAdapter(config_dir=tmp_path / "nested" / "nest")
    first = _config("git+https://github.com/jbb10/nest", "0.1.3", datetime(2026, 2, 12, tzinfo=UTC))
    second = _config(
        "git+https://example.org/fork", "0.2.0", datetime(2026, 3, 1, 8, 30, tzinfo=UTC)
    )

    adapter.save(first)
    assert adapter.load() == first
    adapter.save(second)

    assert adapter.load() == second
    assert adapter.config_path() == tmp_path / "nested" / "nest" / "config.toml"


@pytest.mark.parametrize(
    ("source", "version"),
    [
        ('file:///Local/"Nest"', "3.1.2"),
        (r"file:///C:\nest", "3.1.2"),
        ("file:///📂/nest\x7f\n", "3.1.2"),
        ("file:///nest", 'dev"build\\1'),
    ],
    ids=["quoted-source", "backslash-source", "unicode-and-controls", "escaped-version"],
)
def test_save_preserves_install_strings(tmp_path: Path, source: str, version: str) -> None:
    adapter = UserConfigAdapter(config_dir=tmp_path)
    config = _config(source, version, datetime(2026, 2, 12, tzinfo=UTC))

    adapter.save(config)

    assert adapter.load() == config


def test_default_config_uses_current_version_and_round_trips(tmp_path: Path) -> None:
    before = datetime.now(tz=UTC)
    config = create_default_config()
    after = datetime.now(tz=UTC)
    adapter = UserConfigAdapter(config_dir=tmp_path)

    adapter.save(config)

    assert config.install.source == "git+https://github.com/jbb10/nest"
    assert config.install.installed_version == __version__
    assert before <= config.install.installed_at <= after
    assert adapter.load() == config
