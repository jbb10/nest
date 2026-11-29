"""Shared test fixtures and mock factories.

This module provides reusable fixtures for testing Nest components.
"""

import os

# Disable ANSI color output deterministically before any Nest/Rich/Click code
# is imported. Typer forces Rich terminal output when GITHUB_ACTIONS is set,
# even though CliRunner defaults to color=False. NO_COLOR removes colors but
# leaves ANSI text styles, so use Typer's import-time terminal opt-out as well.
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"
os.environ["NO_COLOR"] = "1"
os.environ.setdefault("CI", "1")

from collections.abc import Iterator
from pathlib import Path

import pytest

from nest.adapters import user_config
from support.llm_environment import LLM_ENV_PREFIXES
from support.loopback_llm import LoopbackLLMServer


@pytest.fixture(autouse=True)
def _isolated_llm_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove inherited LLM configuration so tests resolve no provider by default."""
    for name in list(os.environ):
        if name.startswith(LLM_ENV_PREFIXES):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _isolated_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point in-process user configuration at a temporary directory."""
    monkeypatch.setattr(user_config, "CONFIG_DIR", tmp_path / "user-config")


@pytest.fixture(autouse=True)
def _isolated_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every test from its own temporary directory, never the repository checkout."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def loopback_llm() -> Iterator[LoopbackLLMServer]:
    """Validating OpenAI-style loopback server; fails the test on any rejected request."""
    with LoopbackLLMServer() as server:
        yield server


E2E_DIRECTORY = Path(__file__).parent / "e2e"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Require the e2e marker on exactly the tests under tests/e2e.

    Runs before marker deselection, so an unmarked E2E test cannot silently drop
    out of `-m e2e` and a marked test elsewhere cannot leak into it.
    """
    unmarked = [
        item.nodeid
        for item in items
        if E2E_DIRECTORY in item.path.parents and item.get_closest_marker("e2e") is None
    ]
    misplaced = [
        item.nodeid
        for item in items
        if E2E_DIRECTORY not in item.path.parents and item.get_closest_marker("e2e") is not None
    ]
    if unmarked or misplaced:
        raise pytest.UsageError(
            "e2e marker must be on every test under tests/e2e and nowhere else.\n"
            f"Unmarked E2E tests: {unmarked}\nE2E-marked tests outside tests/e2e: {misplaced}"
        )
