"""E2E-specific fixtures for CLI testing.

Provides fixtures for running CLI commands via subprocess and managing
temporary project directories.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import pytest

from support.llm_environment import LLM_ENV_PREFIXES

# ── Live LLM canary settings ───────────────────────────────────────────────────
# Only tests marked `live_llm` reach a real provider. The endpoint and models are
# fixed here; only the key comes from the environment. The key is captured at
# import time because the autouse isolation fixture removes it from os.environ
# before each test.
_LIVE_LLM_ENDPOINT = "https://jbb-ai-proxy.azurewebsites.net/v1"
_LIVE_LLM_MODEL = "gpt-6-luna"
_LIVE_LLM_API_KEY = os.environ.get("NEST_LLM_API_KEY", "")

_Test = TypeVar("_Test", bound=Callable[..., object])


def docling_available() -> bool:
    """Check if Docling package is installed and models are downloaded."""
    try:
        import docling  # noqa: F401
    except ImportError:
        return False
    from nest.adapters.docling_downloader import DoclingModelDownloader

    cache_dir = DoclingModelDownloader().get_cache_path()
    return cache_dir.exists() and any(cache_dir.iterdir())


skip_without_docling = pytest.mark.skipif(
    not docling_available(),
    reason="Docling models not downloaded. Run 'nest init' first.",
)


def llm_available() -> bool:
    """Check if the live LLM key was provided through NEST_LLM_API_KEY."""
    return bool(_LIVE_LLM_API_KEY)


def skip_without_llm(test: _Test) -> _Test:
    """Mark a test as a live LLM test and skip it when no live key is available."""
    skip = pytest.mark.skipif(
        not llm_available(),
        reason="live_llm test skipped: NEST_LLM_API_KEY is not set",
    )
    return pytest.mark.live_llm(skip(test))


def llm_env_vars() -> dict[str, str]:
    """Return the explicit live provider configuration for one subprocess."""
    return {
        "NEST_LLM_API_KEY": _LIVE_LLM_API_KEY,
        "NEST_LLM_ENDPOINT": _LIVE_LLM_ENDPOINT,
        "NEST_LLM_MODEL": _LIVE_LLM_MODEL,
        "NEST_LLM_VISION_MODEL": _LIVE_LLM_MODEL,
    }


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Print temp directory path at the end of E2E test runs."""
    # Only print if we actually ran E2E tests (check if any were collected)
    if not any(item.get_closest_marker("e2e") for item in session.items):
        return

    # Get the pytest temp directory from environment
    tmpdir = os.environ.get("TMPDIR", "/tmp")
    user = os.environ.get("USER", "unknown")
    pytest_tmp = Path(tmpdir) / f"pytest-of-{user}" / "pytest-current"

    if pytest_tmp.exists():
        # Resolve symlink to actual path
        actual_path = pytest_tmp.resolve()
        print(f"\n\n📁 E2E test artifacts: {actual_path}")
        print(f"   Quick access: open $TMPDIR/pytest-of-{user}/pytest-current\n")


@dataclass
class CLIResult:
    """Result from running a CLI command."""

    exit_code: int
    stdout: str
    stderr: str


def run_cli(
    args: list[str],
    cwd: Path,
    timeout: int = 300,
    env: dict[str, str] | None = None,
) -> CLIResult:
    """Run a nest CLI command via subprocess.

    Args:
        args: Command arguments (without 'nest' prefix).
        cwd: Working directory for the command.
        timeout: Timeout in seconds. Default 300s for Docling processing.
        env: Optional extra environment variables merged into the subprocess
            environment. Values override the credential-free test process environment.

    Returns:
        CLIResult with exit code, stdout, and stderr.
    """
    repo_root = Path(__file__).resolve().parents[2]
    src_path = repo_root / "src"

    # tests/conftest.py removes inherited LLM settings before each test.
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    existing_pythonpath = merged_env.get("PYTHONPATH", "")
    if existing_pythonpath:
        merged_env["PYTHONPATH"] = f"{src_path}{os.pathsep}{existing_pythonpath}"
    else:
        merged_env["PYTHONPATH"] = str(src_path)

    try:
        result = subprocess.run(
            [sys.executable, "-m", "nest.cli.main", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=merged_env,
        )
    except subprocess.TimeoutExpired as exc:
        # The expired subprocess is killed with its output captured so far;
        # surface it instead of letting the bare TimeoutExpired discard it.
        partial_stdout = exc.stdout or ""
        partial_stderr = exc.stderr or ""
        pytest.fail(
            f"CLI did not exit within {timeout}s: nest {' '.join(args)}\n"
            f"--- partial stdout ---\n{partial_stdout}\n"
            f"--- partial stderr ---\n{partial_stderr}",
            pytrace=False,
        )
    return CLIResult(
        exit_code=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
    )


@pytest.fixture
def fresh_temp_dir(tmp_path: Path) -> Path:
    """Create a fresh temp directory for a single test.

    Use this when tests need isolated directories that don't share state.
    Tests that don't need nest init (like init tests themselves) use this.
    """
    return tmp_path


@pytest.fixture(scope="session")
def pristine_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Initialize one credential-free project per worker session, never mutated.

    Tests receive copies through ``initialized_project``; nothing runs inside
    this directory after the single ``nest init``. The scaffold holds no
    absolute paths, so a copy is indistinguishable from a fresh init.
    """
    scaffold = tmp_path_factory.mktemp("pristine_project")
    # Per-test isolation fixtures do not apply to session scope, so strip
    # inherited LLM settings here.
    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith(LLM_ENV_PREFIXES):
                patch.delenv(name)
        result = run_cli(["init"], cwd=scaffold)
    assert result.exit_code == 0, f"Init failed: {result.stderr}"
    return scaffold


@pytest.fixture
def initialized_project(pristine_project: Path, fresh_temp_dir: Path) -> Path:
    """Return a private copy of a freshly initialized Nest project.

    The copy lives in the test's own temp directory, so mutations (sources,
    outputs, manifest) never reach the scaffold or another test.

    Returns:
        Path to the project directory (containing _nest_sources/, _nest_context/, etc.).
    """
    shutil.copytree(pristine_project, fresh_temp_dir, dirs_exist_ok=True)
    return fresh_temp_dir


@pytest.fixture
def sample_documents(initialized_project: Path) -> Path:
    """Copy fixture files to _nest_sources in nested structure.

    Depends on initialized_project to ensure _nest_sources/ exists.

    Creates:
        _nest_sources/reports/quarterly.pdf
        _nest_sources/reports/summary.docx
        _nest_sources/presentations/deck.pptx
        _nest_sources/presentations/data.xlsx

    Returns:
        Path to the project directory (for use in sync tests).
    """
    fixtures_dir = Path(__file__).parent / "fixtures"
    raw_inbox = initialized_project / "_nest_sources"

    # Create nested structure
    reports_dir = raw_inbox / "reports"
    presentations_dir = raw_inbox / "presentations"
    reports_dir.mkdir(parents=True, exist_ok=True)
    presentations_dir.mkdir(parents=True, exist_ok=True)

    # Copy fixtures to nested structure
    shutil.copy(fixtures_dir / "quarterly.pdf", reports_dir / "quarterly.pdf")
    shutil.copy(fixtures_dir / "summary.docx", reports_dir / "summary.docx")
    shutil.copy(fixtures_dir / "deck.pptx", presentations_dir / "deck.pptx")
    shutil.copy(fixtures_dir / "data.xlsx", presentations_dir / "data.xlsx")

    return initialized_project
