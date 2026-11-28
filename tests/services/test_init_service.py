"""InitService tests on a real project directory.

Only the model downloader is substituted, because it reaches the network.
"""

from pathlib import Path

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.agents.vscode_writer import VSCodeAgentWriter
from nest.core.exceptions import ModelError, NestError
from nest.core.models import Activity
from nest.core.paths import CONTEXT_TEXT_EXTENSIONS, SUPPORTED_EXTENSIONS
from nest.services.init_service import InitService


class FakeModelDownloader:
    """Model cache that reports a fixed state and can fail its download."""

    def __init__(self, *, cached: bool, failure: Exception | None = None) -> None:
        self._cached = cached
        self._failure = failure
        self.downloads = 0

    def are_models_cached(self) -> bool:
        return self._cached

    def download_if_needed(self, progress: bool = True) -> bool:
        self.downloads += 1
        if self._failure is not None:
            raise self._failure
        self._cached = True
        return True

    def get_cache_path(self) -> Path:
        return Path("unused")

    def get_cache_size(self) -> int:
        return 0

    def get_cache_status(self) -> str:
        return "exists" if self._cached else "not_created"


def _service(downloader: FakeModelDownloader) -> InitService:
    filesystem = FileSystemAdapter()
    return InitService(
        filesystem=filesystem,
        manifest=ManifestAdapter(),
        agent_writer=VSCodeAgentWriter(filesystem=filesystem),
        model_downloader=downloader,  # type: ignore[arg-type]
    )


def _init(project: Path, *, cached: bool = True) -> FakeModelDownloader:
    downloader = FakeModelDownloader(cached=cached)
    _service(downloader).execute(project)
    return downloader


def _active_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def test_init_creates_structure_manifest_agents_and_git_files(tmp_path: Path) -> None:
    downloader = _init(tmp_path)

    assert list((tmp_path / "_nest_sources").iterdir()) == []
    assert list((tmp_path / "_nest_context").iterdir()) == []
    manifest = ManifestAdapter().load(tmp_path)
    assert manifest.files == {}
    agent = (tmp_path / ".github" / "agents" / "nest.agent.md").read_text(encoding="utf-8")
    assert agent.startswith("---\nname: nest-master-coordinator\n")
    assert ".nest/00_MASTER_INDEX.md" in agent
    assert _active_lines(tmp_path / ".gitignore") == [".nest/errors.log"]
    assert downloader.downloads == 0


def test_init_refuses_an_existing_project_without_changing_it(tmp_path: Path) -> None:
    _init(tmp_path)
    tracked = [
        tmp_path / ".nest" / "manifest.json",
        tmp_path / ".gitignore",
        tmp_path / ".gitattributes",
        tmp_path / ".github" / "agents" / "nest.agent.md",
    ]
    before = {path: path.read_bytes() for path in tracked}

    with pytest.raises(NestError, match="already exists"):
        _init(tmp_path)

    assert {path: path.read_bytes() for path in tracked} == before


def test_init_writes_new_git_files_with_lf_and_every_supported_format(tmp_path: Path) -> None:
    _init(tmp_path)

    gitignore = (tmp_path / ".gitignore").read_bytes()
    gitattributes = (tmp_path / ".gitattributes").read_bytes()
    assert b"\r" not in gitignore
    assert b"\r" not in gitattributes
    lines = gitattributes.decode("utf-8").splitlines()
    for ext in SUPPORTED_EXTENSIONS:
        assert f"_nest_sources/**/*{ext} binary" in lines
    for ext in CONTEXT_TEXT_EXTENSIONS:
        assert f"_nest_sources/**/*{ext} text eol=lf" in lines
        assert f"_nest_context/**/*{ext} text eol=lf" in lines
    for ext in (".json", ".md", ".yaml"):
        assert f".nest/**/*{ext} text eol=lf" in lines


def test_init_preserves_existing_git_lines_and_does_not_duplicate_nest_entries(
    tmp_path: Path,
) -> None:
    (tmp_path / ".gitignore").write_text(
        "*.pyc\n.nest/errors.log\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / ".gitattributes").write_text("*.jpg binary\n", encoding="utf-8", newline="\n")

    _init(tmp_path)

    ignore = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ignore.splitlines()[0] == "*.pyc"
    assert ignore.count(".nest/errors.log") == 1
    attributes = (tmp_path / ".gitattributes").read_bytes()
    assert b"\r" not in attributes
    assert attributes.decode("utf-8").splitlines()[0] == "*.jpg binary"
    assert attributes.count(b"_nest_sources/**/*.pdf binary") == 1


def test_init_appends_to_git_files_without_a_trailing_newline(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_bytes(b"*.pyc")
    (tmp_path / ".gitattributes").write_bytes(b"*.jpg binary")

    _init(tmp_path)

    assert _active_lines(tmp_path / ".gitignore") == ["*.pyc", ".nest/errors.log"]
    assert _active_lines(tmp_path / ".gitattributes")[0] == "*.jpg binary"
    assert b"\r" not in (tmp_path / ".gitattributes").read_bytes()


def test_init_reports_stages_and_downloads_only_when_models_are_missing(tmp_path: Path) -> None:
    cached_stages: list[Activity] = []
    cached = FakeModelDownloader(cached=True)
    _service(cached).execute(tmp_path / "cached", activity_callback=cached_stages.append)
    missing_stages: list[Activity] = []
    missing = FakeModelDownloader(cached=False)
    _service(missing).execute(tmp_path / "missing", activity_callback=missing_stages.append)

    assert [a.stage for a in cached_stages] == ["scaffolding", "agents", "preparing"]
    assert cached.downloads == 0
    assert [a.stage for a in missing_stages] == [
        "scaffolding",
        "agents",
        "preparing",
        "downloading",
    ]
    assert missing.downloads == 1


def test_init_surfaces_a_model_download_failure(tmp_path: Path) -> None:
    downloader = FakeModelDownloader(cached=False, failure=ModelError("network down"))

    with pytest.raises(ModelError, match="network down"):
        _service(downloader).execute(tmp_path)
