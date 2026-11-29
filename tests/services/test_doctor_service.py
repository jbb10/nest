"""DoctorService tests: diagnosis and repair of real project directories.

Environment probes (interpreter version, uv, git tags, model cache) are
substituted at their process or network boundary. Project checks and repairs
run against real files under ``tmp_path``.
"""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.adapters.project_checker import ProjectChecker
from nest.agents.vscode_writer import VSCodeAgentWriter
from nest.core.checksum import compute_sha256
from nest.core.exceptions import ConfigError
from nest.core.paths import AGENT_DIR, AGENT_FILES
from nest.services.doctor_service import (
    DoctorService,
    EnvironmentReport,
    EnvironmentStatus,
    ModelReport,
    ModelStatus,
    ProjectReport,
    ProjectStatus,
    RemediationReport,
    RemediationResult,
    list_issues,
)

_LLM_ENV_VARS = (
    "NEST_LLM_API_KEY",
    "NEST_API_KEY",
    "OPENAI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "NEST_AI_API_KEY",
    "NEST_AI_ENDPOINT",
    "NEST_AI_MODEL",
    "NEST_AI_VISION_MODEL",
)


@pytest.fixture(autouse=True)
def _no_llm_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _LLM_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class FakeModelChecker:
    """Model cache with a fixed state and an optional download failure."""

    def __init__(
        self,
        *,
        cached: bool = True,
        size: int = 1_800_000_000,
        cache_status: str = "exists",
        download_failure: Exception | None = None,
    ) -> None:
        self._cached = cached
        self._size = size
        self._cache_status = cache_status
        self._download_failure = download_failure
        self.downloads = 0

    def are_models_cached(self) -> bool:
        return self._cached

    def get_cache_path(self) -> Path:
        return Path("models-cache")

    def get_cache_size(self) -> int:
        return self._size

    def get_cache_status(self) -> str:
        return self._cache_status

    def download_if_needed(self, progress: bool = True) -> bool:
        self.downloads += 1
        if self._download_failure is not None:
            raise self._download_failure
        self._cached = True
        return True


class FailingSaveManifest(ManifestAdapter):
    """Real manifest adapter whose save always fails, as on a read-only volume."""

    def save(self, project_dir: Path, manifest: object) -> None:  # type: ignore[override]
        raise OSError("manifest volume is read-only")


def _service(
    *,
    model_checker: FakeModelChecker | None = None,
    manifest_adapter: ManifestAdapter | None = None,
    with_project_checker: bool = True,
) -> DoctorService:
    filesystem = FileSystemAdapter()
    return DoctorService(
        model_checker=model_checker,
        project_checker=ProjectChecker() if with_project_checker else None,
        manifest_adapter=manifest_adapter or ManifestAdapter(),
        filesystem=filesystem,
        agent_writer=VSCodeAgentWriter(filesystem),
    )


def _make_project(root: Path) -> Path:
    """Create a healthy project on disk."""
    (root / "_nest_sources").mkdir(parents=True)
    (root / "_nest_context").mkdir()
    ManifestAdapter().create(root)
    VSCodeAgentWriter(FileSystemAdapter()).generate_all(root / AGENT_DIR)
    return root


def _check(root: Path) -> ProjectStatus:
    report = _service().check_project(root)
    assert report is not None
    return report.status


def _env(**overrides: str) -> EnvironmentReport:
    statuses = {"python": "pass", "uv": "pass", "nest": "pass", **overrides}
    return EnvironmentReport(
        python=EnvironmentStatus("Python", statuses["python"], "3.11.5"),
        uv=EnvironmentStatus("uv", statuses["uv"], "0.4.12"),
        nest=EnvironmentStatus("Nest", statuses["nest"], "1.0.0"),
    )


def _project_status(
    manifest: str = "valid", agent: bool = True, folders: str = "intact"
) -> ProjectStatus:
    return ProjectStatus(
        manifest_status=manifest,
        manifest_version="1.0.0" if manifest == "valid" else None,
        current_version="1.0.0",
        agent_file_present=agent,
        folders_status=folders,
        meta_folder_present=True,
        legacy_layout_detected=False,
        suggestions=[],
    )


def _uv_run(stdout: str, returncode: int = 0) -> MagicMock:
    return MagicMock(return_value=MagicMock(returncode=returncode, stdout=stdout))


def _check_environment(
    *,
    python: tuple[int, int, int] = (3, 12, 4),
    uv_path: str | None = "/usr/local/bin/uv",
    uv_run: MagicMock | None = None,
    service: DoctorService | None = None,
) -> EnvironmentReport:
    with (
        patch("sys.version_info", python),
        patch("shutil.which", return_value=uv_path),
        patch("subprocess.run", uv_run or _uv_run("uv 0.4.12 (abc123)\n")),
    ):
        return (service or DoctorService()).check_environment()


class TestEnvironmentChecks:
    @pytest.mark.parametrize(
        ("version", "status"),
        [((3, 12, 4), "pass"), ((3, 11, 5), "pass"), ((3, 11, 4), "fail"), ((3, 10, 14), "fail")],
    )
    def test_python_minimum_is_3_11_5(self, version: tuple[int, int, int], status: str) -> None:
        report = _check_environment(python=version)

        assert report.python.status == status
        assert report.python.current_value == ".".join(map(str, version))
        if status == "fail":
            assert "3.11.5" in (report.python.message or "")
            assert report.python.suggestion is not None

    def test_uv_version_is_read_from_its_output(self) -> None:
        report = _check_environment()

        assert report.uv.status == "pass"
        assert report.uv.current_value == "0.4.12"

    def test_missing_uv_fails_with_install_pointer(self) -> None:
        report = _check_environment(uv_path=None)

        assert report.uv.status == "fail"
        assert report.uv.current_value == "not found"
        assert "astral.sh" in (report.uv.suggestion or "")

    @pytest.mark.parametrize(
        "uv_run",
        [
            _uv_run("uv\n"),
            _uv_run("", returncode=1),
            MagicMock(side_effect=subprocess.TimeoutExpired("uv", 5)),
        ],
        ids=["no-version-in-output", "nonzero-exit", "timeout"],
    )
    def test_unreadable_uv_version_warns_without_failing(self, uv_run: MagicMock) -> None:
        report = _check_environment(uv_run=uv_run)

        assert report.uv.status == "warning"
        assert report.uv.current_value == "found"
        assert report.all_pass is True

    @pytest.mark.parametrize(
        ("tags", "status"),
        [(["v1.0.0"], "pass"), (["v1.2.0", "v1.0.0"], "warning"), (ConfigError("offline"), "pass")],
        ids=["current", "update-available", "offline"],
    )
    def test_nest_version_compares_with_remote_tags(
        self, tags: list[str] | ConfigError, status: str
    ) -> None:
        git = MagicMock()
        if isinstance(tags, ConfigError):
            git.list_tags.side_effect = tags
        else:
            git.list_tags.return_value = tags
        config = MagicMock()
        config.load.return_value = MagicMock(install=MagicMock(source="git+https://example/nest"))
        service = DoctorService(git_client=git, user_config=config)

        with patch("nest.__version__", "1.0.0"):
            report = _check_environment(service=service)

        assert report.nest.status == status
        assert report.nest.current_value == "1.0.0"
        if status == "warning":
            assert "1.2.0 available" in (report.nest.message or "")
            assert "nest update" in (report.nest.suggestion or "")

    def test_nest_version_without_user_config_reports_current_version(self) -> None:
        config = MagicMock()
        config.load.return_value = None

        with patch("nest.__version__", "1.0.0"):
            report = _check_environment(service=DoctorService(MagicMock(), user_config=config))

        assert report.nest.status == "pass"
        assert report.nest.current_value == "1.0.0"

    def test_a_failing_check_makes_the_report_fail(self) -> None:
        assert _env(nest="warning").all_pass is True
        assert _env(python="fail").all_pass is False


class TestLLMConfigCheck:
    def test_configured_llm_names_the_variable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NEST_LLM_API_KEY", "k")

        status = _check_environment().llm

        assert status is not None
        assert status.status == "pass"
        assert status.current_value == "configured"
        assert status.message == "via NEST_LLM_API_KEY"

    def test_legacy_nest_ai_vars_warn_and_point_at_config_llm(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("NEST_AI_API_KEY", "old")
        monkeypatch.setenv("NEST_AI_ENDPOINT", "https://old")

        status = _check_environment().llm

        assert status is not None
        assert status.status == "warning"
        assert status.current_value == "not configured"
        assert status.message == "NEST_AI_API_KEY, NEST_AI_ENDPOINT no longer read"
        assert "nest config llm" in (status.suggestion or "")

    def test_unconfigured_llm_is_optional(self) -> None:
        status = _check_environment().llm

        assert status is not None
        assert status.status == "pass"
        assert status.current_value == "not configured"
        assert status.message == "optional"


class TestModelReport:
    def test_cached_models_report_their_size(self) -> None:
        report = _service(model_checker=FakeModelChecker()).check_ml_models()

        assert report is not None
        assert report.all_pass is True
        assert report.models.size_bytes == 1_800_000_000
        assert report.models.suggestion is None

    @pytest.mark.parametrize("cache_status", ["not_created", "empty"])
    def test_uncached_models_suggest_init(self, cache_status: str) -> None:
        checker = FakeModelChecker(cached=False, size=0, cache_status=cache_status)

        report = _service(model_checker=checker).check_ml_models()

        assert report is not None
        assert report.all_pass is False
        assert report.models.size_bytes is None
        assert report.models.cache_status == cache_status
        assert report.models.suggestion == "Run `nest init` to download models"

    def test_no_report_without_a_model_checker(self) -> None:
        assert _service().check_ml_models() is None


class TestCheckProject:
    def test_no_report_without_a_project_checker(self, tmp_path: Path) -> None:
        assert _service(with_project_checker=False).check_project(tmp_path) is None

    def test_healthy_project_passes(self, tmp_path: Path) -> None:
        report = _service().check_project(_make_project(tmp_path))

        assert report is not None
        assert report.all_pass is True
        assert report.status.manifest_status == "valid"
        assert report.status.folders_status == "intact"
        assert report.status.suggestions == []

    def test_missing_manifest_suggests_init(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").unlink()

        status = _check(tmp_path)

        assert status.manifest_status == "missing"
        assert status.manifest_version is None
        assert "nest init" in " ".join(status.suggestions)

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("{not json", "invalid_json"),
            (json.dumps({"files": "wrong"}), "invalid_structure"),
        ],
    )
    def test_unreadable_manifest_is_classified_and_points_at_fix(
        self, tmp_path: Path, content: str, expected: str
    ) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").write_text(content, encoding="utf-8")

        status = _check(tmp_path)

        assert status.manifest_status == expected
        assert status.manifest_version is None
        assert "nest doctor --fix" in " ".join(status.suggestions)

    def test_manifest_from_another_version_suggests_update(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        manifest_path = tmp_path / ".nest" / "manifest.json"
        data = json.loads(manifest_path.read_text("utf-8"))
        data["nest_version"] = "0.0.1"
        manifest_path.write_text(json.dumps(data), encoding="utf-8")

        status = _check(tmp_path)

        assert status.manifest_status == "version_mismatch"
        assert status.manifest_version == "0.0.1"
        assert "nest update" in " ".join(status.suggestions)

    def test_missing_agent_files_are_named(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / AGENT_DIR / AGENT_FILES[0]).unlink()

        report = _service().check_project(tmp_path)

        assert report is not None
        assert report.status.agent_file_present is False
        assert report.all_pass is False
        assert f"Missing agent files: {AGENT_FILES[0]}" in report.status.suggestions

    @pytest.mark.parametrize(
        ("missing", "expected"),
        [
            (["_nest_sources"], "sources_missing"),
            (["_nest_context"], "context_missing"),
            (["_nest_sources", "_nest_context"], "both_missing"),
        ],
    )
    def test_missing_folders_are_classified(
        self, tmp_path: Path, missing: list[str], expected: str
    ) -> None:
        _make_project(tmp_path)
        for name in missing:
            (tmp_path / name).rmdir()

        status = _check(tmp_path)

        assert status.folders_status == expected
        assert "nest init" in " ".join(status.suggestions)


class TestListIssues:
    def test_all_passing_reports_no_issues(self) -> None:
        model = ModelReport(ModelStatus(True, 1, Path("m"), "exists"))

        assert list_issues(_env(), model, ProjectReport(_project_status())) == []
        assert list_issues(_env(), None, None) == []

    def test_environment_failure_carries_its_message(self) -> None:
        env = EnvironmentReport(
            python=EnvironmentStatus("Python", "fail", "3.9", message="requires 3.11.5+"),
            uv=EnvironmentStatus("uv", "pass", "0.4.12"),
            nest=EnvironmentStatus("Nest", "pass", "1.0.0"),
            llm=EnvironmentStatus("LLM", "fail", "broken", message="bad"),
        )

        assert list_issues(env, None, None) == [
            "Python check failed (requires 3.11.5+)",
            "LLM check failed (bad)",
        ]

    def test_combined_environment_model_and_project_issues(self) -> None:
        model = ModelReport(ModelStatus(False, None, Path("m"), "not_created"))
        project = ProjectReport(
            _project_status(manifest="missing", agent=False, folders="both_missing")
        )

        assert list_issues(_env(), model, project) == [
            "ML models not cached",
            "Manifest missing",
            "Agent files missing",
            "Project folders missing",
        ]

    def test_each_distinct_manifest_and_folder_state_has_its_own_issue(self) -> None:
        def issues(**kwargs: str) -> list[str]:
            return list_issues(_env(), None, ProjectReport(_project_status(**kwargs)))

        assert issues(manifest="invalid_json") == ["Manifest has invalid JSON"]
        assert issues(manifest="version_mismatch") == ["Manifest version mismatch"]
        assert issues(folders="sources_missing") == ["_nest_sources/ folder missing"]
        assert issues(folders="context_missing") == ["_nest_context/ folder missing"]


class TestRemediationReport:
    def test_success_and_attempt_flags_follow_the_results(self) -> None:
        ok = RemediationResult("a", True, True, "done")
        failed = RemediationResult("b", True, False, "boom")
        declined = RemediationResult("c", False, False, "User declined")

        assert RemediationReport([ok, ok]).all_succeeded is True
        assert RemediationReport([ok, failed]).all_succeeded is False
        declined_only = RemediationReport([declined])
        assert declined_only.all_succeeded is True
        assert declined_only.any_attempted is False
        assert RemediationReport([]).any_attempted is False
        assert RemediationReport([ok, declined]).any_attempted is True


def _processed_source(root: Path, name: str, content: bytes) -> str:
    """Create a source with its prepared output; return the source checksum."""
    source = root / "_nest_sources" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    output = (root / "_nest_context" / name).with_suffix(".md")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("# prepared", encoding="utf-8")
    return compute_sha256(source)


class TestRepairs:
    def test_recreate_folders_creates_only_what_is_missing(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / "_nest_context").rmdir()
        (tmp_path / "_nest_sources" / "keep.pdf").write_bytes(b"x")

        result = _service().recreate_folders(tmp_path)

        assert (result.attempted, result.success) == (True, True)
        assert (tmp_path / "_nest_context").is_dir()
        assert (tmp_path / "_nest_sources" / "keep.pdf").read_bytes() == b"x"
        assert _service().recreate_folders(tmp_path).attempted is False

    def test_rebuild_manifest_restores_only_sources_with_prepared_output(
        self, tmp_path: Path
    ) -> None:
        _make_project(tmp_path)
        nested_hash = _processed_source(tmp_path, "reports/q1.pdf", b"q1")
        (tmp_path / "_nest_sources" / "unprepared.pdf").write_bytes(b"u")
        (tmp_path / ".nest" / "manifest.json").write_text("{broken", encoding="utf-8")

        result = _service().rebuild_manifest(tmp_path)

        assert (result.attempted, result.success) == (True, True)
        manifest = ManifestAdapter().load(tmp_path)
        assert list(manifest.files) == [str(Path("reports/q1.pdf"))]
        entry = manifest.files[str(Path("reports/q1.pdf"))]
        assert entry.sha256 == nested_hash
        assert entry.output == str(Path("reports/q1.md"))
        assert entry.status == "success"

    def test_rebuild_manifest_without_sources_writes_an_empty_manifest(
        self, tmp_path: Path
    ) -> None:
        result = _service().rebuild_manifest(tmp_path)

        assert result.success is True
        assert ManifestAdapter().load(tmp_path).files == {}

    def test_regenerate_agent_files_restores_every_agent_file(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        for name in AGENT_FILES:
            (tmp_path / AGENT_DIR / name).unlink()

        result = _service().regenerate_agent_file(tmp_path)

        assert (result.attempted, result.success) == (True, True)
        assert all((tmp_path / AGENT_DIR / name).is_file() for name in AGENT_FILES)

    def test_download_models_reports_success_failure_and_absence(self) -> None:
        good = FakeModelChecker(cached=False)
        bad = FakeModelChecker(cached=False, download_failure=RuntimeError("network down"))

        assert _service(model_checker=good).download_models().success is True
        assert good.downloads == 1
        failed = _service(model_checker=bad).download_models()
        assert (failed.attempted, failed.success) == (True, False)
        assert "network down" in failed.message
        absent = _service().download_models()
        assert (absent.attempted, absent.success) == (False, False)

    def test_repairs_without_their_adapters_are_not_attempted(self, tmp_path: Path) -> None:
        bare = DoctorService()

        for result in (bare.rebuild_manifest(tmp_path), bare.recreate_folders(tmp_path)):
            assert (result.attempted, result.success) == (False, False)
            assert "not available" in result.message.lower()


def _diagnose(service: DoctorService, root: Path) -> ProjectReport:
    report = service.check_project(root)
    assert report is not None
    return report


class TestRemediation:
    def test_auto_repair_fixes_manifest_folders_and_agents_on_disk(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").unlink()
        (tmp_path / "_nest_sources").rmdir()
        (tmp_path / "_nest_context").rmdir()
        (tmp_path / AGENT_DIR / AGENT_FILES[1]).unlink()
        service = _service()

        report = service.remediate_issues_auto(tmp_path, _env(), None, _diagnose(service, tmp_path))

        assert [r.issue for r in report.results] == [
            "missing_folders",
            "corrupt_manifest",
            "missing_agent_file",
        ]
        assert report.all_succeeded is True
        assert _diagnose(service, tmp_path).all_pass is True

    def test_auto_repair_does_nothing_for_a_healthy_project(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        service = _service()
        before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

        report = service.remediate_issues_auto(tmp_path, _env(), None, _diagnose(service, tmp_path))

        assert report.results == []
        assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before

    def test_a_failed_repair_does_not_stop_the_later_ones(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").write_text("{broken", encoding="utf-8")
        (tmp_path / AGENT_DIR / AGENT_FILES[0]).unlink()
        service = _service(manifest_adapter=FailingSaveManifest())

        report = service.remediate_issues_auto(tmp_path, _env(), None, _diagnose(service, tmp_path))

        manifest_result, agent_result = report.results
        assert manifest_result.issue == "corrupt_manifest"
        assert manifest_result.success is False
        assert "read-only" in manifest_result.message
        assert agent_result.issue == "missing_agent_file"
        assert agent_result.success is True
        assert (tmp_path / AGENT_DIR / AGENT_FILES[0]).is_file()
        assert report.all_succeeded is False

    def test_uncached_models_are_downloaded_first(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / AGENT_DIR / AGENT_FILES[0]).unlink()
        checker = FakeModelChecker(cached=False, cache_status="not_created")
        service = _service(model_checker=checker)
        models = service.check_ml_models()

        report = service.remediate_issues_auto(
            tmp_path, _env(), models, _diagnose(service, tmp_path)
        )

        assert [r.issue for r in report.results] == ["missing_models", "missing_agent_file"]
        assert checker.downloads == 1

    def test_interactive_repair_asks_per_issue_and_leaves_declined_ones_alone(
        self, tmp_path: Path
    ) -> None:
        _make_project(tmp_path)
        (tmp_path / "_nest_sources").rmdir()
        (tmp_path / AGENT_DIR / AGENT_FILES[0]).unlink()
        service = _service()
        asked: list[str] = []

        def decline_folders(prompt: str) -> bool:
            asked.append(prompt)
            return "folders" not in prompt

        report = service.remediate_issues_interactive(
            tmp_path, _env(), None, _diagnose(service, tmp_path), decline_folders
        )

        assert asked == ["Recreate missing project folders?", "Regenerate agent files?"]
        folders, agent = report.results
        assert (folders.attempted, folders.message) == (False, "User declined")
        assert agent.success is True
        assert not (tmp_path / "_nest_sources").exists()
        assert (tmp_path / AGENT_DIR / AGENT_FILES[0]).is_file()
        assert report.any_attempted is True

    def test_declining_everything_changes_nothing(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").unlink()
        service = _service()

        report = service.remediate_issues_interactive(
            tmp_path, _env(), None, _diagnose(service, tmp_path), lambda prompt: False
        )

        assert report.any_attempted is False
        assert not (tmp_path / ".nest" / "manifest.json").exists()

    def test_legacy_metadata_is_migrated_into_the_meta_directory(self, tmp_path: Path) -> None:
        _make_project(tmp_path)
        (tmp_path / ".nest" / "manifest.json").rename(tmp_path / ".nest_manifest.json")
        service = _service()
        diagnosis = _diagnose(service, tmp_path)
        assert diagnosis.status.legacy_layout_detected is True

        report = service.remediate_issues_auto(tmp_path, _env(), None, diagnosis)

        assert "legacy_layout" in [r.issue for r in report.results]
        assert not (tmp_path / ".nest_manifest.json").exists()
        assert (tmp_path / ".nest" / "manifest.json").is_file()
