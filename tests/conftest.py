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
from typing import Literal

import pytest

from nest.adapters import user_config
from nest.core.models import Manifest
from support.loopback_llm import LoopbackLLMServer

# Environment variable prefixes that configure an LLM provider or carry
# credentials. Ordinary tests never inherit them from the developer's shell or CI.
LLM_ENV_PREFIXES = ("NEST_", "OPENAI_", "AZURE_OPENAI_")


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


class MockFileSystem:
    """Mock filesystem for testing.

    Implements FileSystemProtocol for unit tests without real I/O.
    """

    def __init__(self) -> None:
        self.created_dirs: list[Path] = []
        self.written_files: dict[Path, str] = {}
        self.existing_paths: set[Path] = set()
        self.file_contents: dict[Path, str] = {}

    def create_directory(self, path: Path) -> None:
        self.created_dirs.append(path)

    def write_text(self, path: Path, content: str) -> None:
        self.written_files[path] = content

    def read_text(self, path: Path) -> str:
        if path in self.file_contents:
            return self.file_contents[path]
        raise FileNotFoundError(f"File not found: {path}")

    def exists(self, path: Path) -> bool:
        return path in self.existing_paths

    def append_text(self, path: Path, content: str) -> None:
        existing = self.written_files.get(path, "")
        self.written_files[path] = existing + content


class MockManifest:
    """Mock manifest adapter for testing.

    Implements ManifestProtocol for unit tests without real I/O.
    """

    def __init__(self, *, manifest_exists: bool = False) -> None:
        self._exists = manifest_exists
        self._manifest: Manifest | None = None
        self.created_manifests: list[Path] = []
        self.saved_manifests: list[tuple[Path, Manifest]] = []

    def exists(self, project_dir: Path) -> bool:
        return self._exists

    def create(self, project_dir: Path) -> Manifest:
        self.created_manifests.append(project_dir)
        return Manifest(nest_version="1.0.0")

    def load(self, project_dir: Path) -> Manifest:
        if self._manifest is not None:
            return self._manifest
        raise FileNotFoundError("No manifest")

    def save(self, project_dir: Path, manifest: Manifest) -> None:
        self.saved_manifests.append((project_dir, manifest))


@pytest.fixture
def mock_filesystem() -> MockFileSystem:
    """Provide a fresh MockFileSystem instance."""
    return MockFileSystem()


@pytest.fixture
def mock_manifest() -> MockManifest:
    """Provide a fresh MockManifest instance."""
    return MockManifest()


@pytest.fixture
def mock_manifest_exists() -> MockManifest:
    """Provide a MockManifest that reports manifest exists."""
    return MockManifest(manifest_exists=True)


class MockAgentWriter:
    """Mock agent writer for testing.

    Implements AgentWriterProtocol for unit tests without real I/O.
    """

    def __init__(self, template_content: str = "rendered-template") -> None:
        self.template_content = template_content
        self.generated_agents: list[Path] = []
        self.generated_all_dirs: list[Path] = []

    def render(self) -> str:
        return self.template_content

    def generate(self, output_path: Path) -> None:
        self.generated_agents.append(output_path)

    def render_all(self) -> dict[str, str]:
        return {
            "nest.agent.md": self.template_content,
            "nest-master-researcher.agent.md": self.template_content,
            "nest-master-synthesizer.agent.md": self.template_content,
            "nest-master-planner.agent.md": self.template_content,
        }

    def generate_all(self, output_dir: Path) -> None:
        self.generated_all_dirs.append(output_dir)


@pytest.fixture
def mock_agent_writer() -> MockAgentWriter:
    """Provide a fresh MockAgentWriter instance."""
    return MockAgentWriter()


@pytest.fixture
def mock_manifest_with_project() -> MockManifest:
    """Provide a MockManifest that exists and returns a manifest."""
    mock = MockManifest(manifest_exists=True)
    mock._manifest = Manifest(nest_version="1.0.0")
    return mock


class MockModelDownloader:
    """Mock model downloader for testing.

    Implements ModelCacheProtocol for unit tests without real downloads.
    """

    def __init__(self, *, models_cached: bool = False) -> None:
        self._cached = models_cached
        self.download_called = False
        self.download_progress = True

    def are_models_cached(self) -> bool:
        return self._cached

    def download_if_needed(self, progress: bool = True) -> bool:
        self.download_called = True
        self.download_progress = progress
        if self._cached:
            return False  # Already cached, no download
        return True  # Downloaded

    def get_cache_path(self) -> Path:
        return Path.home() / ".cache" / "docling" / "models"

    def get_cache_size(self) -> int:
        return 1_800_000_000 if self._cached else 0

    def get_cache_status(self) -> Literal["exists", "empty", "not_created"]:
        return "exists" if self._cached else "not_created"


@pytest.fixture
def mock_model_downloader() -> MockModelDownloader:
    """Provide a fresh MockModelDownloader instance."""
    return MockModelDownloader()


@pytest.fixture
def mock_model_downloader_cached() -> MockModelDownloader:
    """Provide a MockModelDownloader with models already cached."""
    return MockModelDownloader(models_cached=True)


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
