"""Tests for DoclingModelDownloader against real cache directories.

Docling's SDK is replaced at the lazy-import seams by a fake backend that
writes the same cache folders and records the calls it receives.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from nest.adapters.docling_downloader import DoclingModelDownloader
from nest.core.exceptions import ModelError

_MODULE = "nest.adapters.docling_downloader"
_DOCLING_FOLDER = "docling-project--docling-models"
_ENGINE_REPOS = (
    "docling-project--docling-layout-heron",
    "docling-project--DocumentFigureClassifier-v2.5",
    "docling-project--docling-models",
)


class FakeBackend:
    """Stands in for the docling SDK and records downloads."""

    def __init__(self, cache_root: Path, hub: Path) -> None:
        self.cache_root = cache_root
        self.hub = hub
        self.download_calls: list[dict[str, object]] = []
        self.engine_progress: list[bool] = []
        self.failures: list[Exception] = []
        self.hub_failures: list[Exception] = []
        self.free_bytes = 10 * 1024**3
        self.sleeps: list[float] = []

    def download_models(self, **kwargs: object) -> None:
        self.download_calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        (self.cache_root / "models" / _DOCLING_FOLDER).mkdir(parents=True, exist_ok=True)

    def engine_downloads(self) -> dict[str, Callable[[bool], None]]:
        def make(repo: str) -> Callable[[bool], None]:
            def download(progress: bool) -> None:
                if self.hub_failures:
                    raise self.hub_failures.pop(0)
                self.engine_progress.append(progress)
                (self.hub / f"models--{repo}").mkdir(parents=True, exist_ok=True)

            return download

        return {repo: make(repo) for repo in _ENGINE_REPOS}


@pytest.fixture
def backend(tmp_path: Path):
    fake = FakeBackend(tmp_path / "docling", tmp_path / "hub")
    usage = lambda _path: SimpleNamespace(free=fake.free_bytes)  # noqa: E731
    with (
        patch(
            f"{_MODULE}._get_docling_settings",
            return_value=SimpleNamespace(cache_dir=fake.cache_root),
        ),
        patch(f"{_MODULE}._get_download_models", return_value=fake.download_models),
        patch(f"{_MODULE}._get_engine_model_downloads", side_effect=fake.engine_downloads),
        patch(f"{_MODULE}._get_hf_hub_cache_dir", return_value=fake.hub),
        patch(f"{_MODULE}.shutil.disk_usage", side_effect=usage),
        patch(f"{_MODULE}.time.sleep", side_effect=fake.sleeps.append),
    ):
        yield fake


def _warm_docling_cache(backend: FakeBackend, *, marker: bool = True) -> None:
    models = backend.cache_root / "models"
    (models / _DOCLING_FOLDER).mkdir(parents=True)
    if marker:
        (models / DoclingModelDownloader.MARKER_FILENAME).touch()


def _warm_hub_cache(backend: FakeBackend, repos: tuple[str, ...] = _ENGINE_REPOS) -> None:
    for repo in repos:
        (backend.hub / f"models--{repo}").mkdir(parents=True)


class TestModelCacheDetection:
    def test_cached_only_when_marker_docling_folder_and_every_hub_folder_exist(
        self, backend: FakeBackend
    ) -> None:
        downloader = DoclingModelDownloader()
        assert downloader.are_models_cached() is False  # nothing

        _warm_docling_cache(backend, marker=False)
        _warm_hub_cache(backend)
        assert downloader.are_models_cached() is False  # folders without marker

        (backend.cache_root / "models" / DoclingModelDownloader.MARKER_FILENAME).touch()
        assert downloader.are_models_cached() is True

    def test_marker_without_docling_folder_is_not_cached(self, backend: FakeBackend) -> None:
        models = backend.cache_root / "models"
        models.mkdir(parents=True)
        (models / DoclingModelDownloader.MARKER_FILENAME).touch()
        _warm_hub_cache(backend)

        assert DoclingModelDownloader().are_models_cached() is False

    def test_missing_hub_folder_is_not_cached(self, backend: FakeBackend) -> None:
        _warm_docling_cache(backend)
        _warm_hub_cache(backend, repos=_ENGINE_REPOS[:2])

        assert DoclingModelDownloader().are_models_cached() is False


class TestDownload:
    def test_download_warms_both_caches_and_second_call_is_skipped(
        self, backend: FakeBackend
    ) -> None:
        downloader = DoclingModelDownloader()

        assert downloader.download_if_needed(progress=True) is True
        assert backend.download_calls == [
            {
                "output_dir": None,
                "force": False,
                "progress": True,
                "with_layout": True,
                "with_tableformer": True,
                "with_code_formula": True,
                "with_picture_classifier": True,
                "with_rapidocr": True,
            }
        ]
        assert backend.engine_progress == [True] * len(_ENGINE_REPOS)
        assert downloader.are_models_cached() is True

        assert downloader.download_if_needed(progress=True) is False
        assert len(backend.download_calls) == 1

    @pytest.mark.parametrize("failed_step", ["docling", "hub"])
    def test_retries_with_exponential_backoff_then_succeeds(
        self, backend: FakeBackend, failed_step: str
    ) -> None:
        errors = [ConnectionError("Network error"), ConnectionError("Network error")]
        if failed_step == "docling":
            backend.failures.extend(errors)
        else:
            backend.hub_failures.extend(errors)

        assert DoclingModelDownloader().download_if_needed(progress=False) is True

        assert backend.sleeps == [1, 2]
        assert DoclingModelDownloader().are_models_cached() is True

    def test_exhausted_retries_clean_docling_cache_but_keep_hub_data(
        self, backend: FakeBackend
    ) -> None:
        backend.failures.extend(ConnectionError("Network error") for _ in range(3))
        unrelated = backend.hub / "models--someone--else"
        unrelated.mkdir(parents=True)
        (unrelated / "weights.bin").write_bytes(b"keep")
        stale_models = backend.cache_root / "models"
        stale_models.mkdir(parents=True)
        (stale_models / "partial.bin").write_bytes(b"partial")

        with pytest.raises(ModelError) as exc_info:
            DoclingModelDownloader().download_if_needed(progress=True)

        assert "Failed to download ML models after 3 attempts" in str(exc_info.value)
        assert "Check your internet connection" in str(exc_info.value)
        assert len(backend.download_calls) == 3
        assert backend.sleeps == [1, 2]
        assert not stale_models.exists()
        assert (unrelated / "weights.bin").read_bytes() == b"keep"

    def test_insufficient_disk_space_fails_before_downloading(self, backend: FakeBackend) -> None:
        backend.free_bytes = 1024**3

        with pytest.raises(ModelError) as exc_info:
            DoclingModelDownloader().download_if_needed(progress=True)

        assert "Insufficient disk space" in str(exc_info.value)
        assert "3000MB required" in str(exc_info.value)
        assert backend.download_calls == []


class TestCacheMetrics:
    def test_missing_empty_and_populated_cache(self, backend: FakeBackend) -> None:
        downloader = DoclingModelDownloader()
        models = backend.cache_root / "models"
        assert downloader.get_cache_path() == models
        assert (downloader.get_cache_status(), downloader.get_cache_size()) == ("not_created", 0)

        (models / "subdir").mkdir(parents=True)
        assert (downloader.get_cache_status(), downloader.get_cache_size()) == ("empty", 0)

        (models / "model1.bin").write_bytes(b"x" * 1000)
        (models / "subdir" / "model2.bin").write_bytes(b"y" * 500)
        assert (downloader.get_cache_status(), downloader.get_cache_size()) == ("exists", 1500)


class TestInstalledDoclingContract:
    """The lazy imports resolve against the installed docling and hub cache layout."""

    def test_engine_downloads_cover_the_hub_folders_checked_for_cache_warmth(self) -> None:
        from nest.adapters.docling_downloader import (
            _get_docling_settings,  # pyright: ignore[reportPrivateUsage]
            _get_download_models,  # pyright: ignore[reportPrivateUsage]
            _get_engine_model_downloads,  # pyright: ignore[reportPrivateUsage]
            _get_hf_hub_cache_dir,  # pyright: ignore[reportPrivateUsage]
        )

        downloads = _get_engine_model_downloads()

        assert set(downloads) >= set(_ENGINE_REPOS[:2])
        assert all(callable(download) for download in downloads.values())
        assert callable(_get_download_models())
        assert _get_docling_settings().cache_dir.is_absolute()
        assert _get_hf_hub_cache_dir().is_absolute()
