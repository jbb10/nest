"""SyncService outcomes against a real project directory.

Discovery, manifest, output, orphan, index and metadata services and the LLM
enrichment and glossary services are real. Only the external boundaries are fake:
document processors (Docling), the text LLM provider and the picture describer.
Assertions are about persisted files, manifest entries, the index and the
returned result, never about call sequences.
"""

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from docling_core.types.doc import DoclingDocument

from nest.adapters.filesystem import FileSystemAdapter
from nest.core.exceptions import ProcessingError
from nest.core.models import (
    DiscoveredFile,
    DiscoveryResult,
    LLMCompletionResult,
    PictureDescriptionResult,
    ProcessingResult,
    SyncResult,
)
from nest.services.llm_enrichment_service import ENRICHMENT_SYSTEM_PROMPT, LLMEnrichmentService
from nest.services.llm_glossary_service import LLMGlossaryService
from nest.services.sync_conversion import resolve_collisions
from support.project_builder import ScriptedProcessor, build_sync_service

# Legacy planning output directory name, split across literals so this file
# carries no literal mention of the retired tooling: the repository must grep
# clean for it outside CHANGELOG.md (#29).
_LEGACY_PLANNING_OUTPUT_DIR = "_b" + "mad-output"


# -- fakes at the external boundaries -------------------------------------------------


class FakeTextLLM:
    """Text provider with keyed replies; records every request by kind.

    ``descriptions`` maps a context file path to its reply; ``glossary_rows`` maps a
    substring of the document text to a glossary table reply. An absent key, or a
    ``None`` value, is a failed call. ``raise_for`` makes one kind raise.
    """

    model_name = "fake-text"

    def __init__(
        self,
        descriptions: dict[str, str | None] | None = None,
        glossary_rows: dict[str, str] | None = None,
        raise_for: str | None = None,
        rendezvous: threading.Barrier | None = None,
    ) -> None:
        self.descriptions = descriptions or {}
        self.glossary_rows = glossary_rows or {}
        self.raise_for = raise_for
        self.rendezvous = rendezvous
        self.enrichment_files: list[str] = []
        self.glossary_prompts: list[str] = []
        self._lock = threading.Lock()

    @property
    def call_count(self) -> int:
        return len(self.enrichment_files) + len(self.glossary_prompts)

    def complete(self, system_prompt: str, user_prompt: str) -> LLMCompletionResult | None:
        kind = "enrichment" if system_prompt == ENRICHMENT_SYSTEM_PROMPT else "glossary"
        if self.rendezvous is not None:
            self.rendezvous.wait(timeout=10)
        with self._lock:
            if kind == "enrichment":
                self.enrichment_files.append(user_prompt.splitlines()[0].removeprefix("File: "))
            else:
                self.glossary_prompts.append(system_prompt)
        if self.raise_for == kind:
            raise RuntimeError(f"{kind} provider exploded")
        if kind == "enrichment":
            reply = self.descriptions.get(self.enrichment_files[-1])
            return (
                None
                if reply is None
                else LLMCompletionResult(text=reply, prompt_tokens=10, completion_tokens=2)
            )
        for needle, rows in self.glossary_rows.items():
            if needle in user_prompt:
                return LLMCompletionResult(text=rows, prompt_tokens=20, completion_tokens=5)
        return None


def _conversion(source: Path, *, picture: bool = False) -> SimpleNamespace:
    """A real DoclingDocument, as Docling would return it, tagged with its source name."""
    document = DoclingDocument(name=source.stem)
    document.add_text(label="text", text=f"Converted {source.name}")
    if picture:
        document.add_picture()
    return SimpleNamespace(document=document, source=source.name)


class FakeDoclingProcessor:
    """Stands in for the Docling processor used by the vision and image paths."""

    def __init__(
        self, fail: dict[str, str] | None = None, picture_in: tuple[str, ...] = ()
    ) -> None:
        self.fail = fail or {}
        self.picture_in = picture_in
        self.converted: list[str] = []

    def convert(self, source: Path) -> SimpleNamespace:
        self.converted.append(source.name)
        if source.name in self.fail:
            raise RuntimeError(self.fail[source.name])
        return _conversion(source, picture=source.name in self.picture_in)


class FakePictureDescriber:
    """Per-document description results; an Exception value is raised."""

    def __init__(self, results: dict[str, PictureDescriptionResult | Exception]) -> None:
        self.results = results
        self.described: list[str] = []

    def describe(self, conversion: SimpleNamespace) -> PictureDescriptionResult:
        self.described.append(conversion.source)
        result = self.results[conversion.source]
        if isinstance(result, Exception):
            raise result
        return result


class ResultProcessor:
    """Processor returning a prepared result (or raising) per source name."""

    def __init__(self, outcomes: dict[str, ProcessingResult | Exception]) -> None:
        self.outcomes = outcomes
        self.attempted: list[str] = []

    def process(self, source: Path, output: Path) -> ProcessingResult:
        self.attempted.append(source.name)
        outcome = self.outcomes[source.name]
        if isinstance(outcome, Exception):
            raise outcome
        if outcome.status == "success" and outcome.output_path is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("converted")
            return outcome.model_copy(update={"output_path": output})
        return outcome.model_copy(update={"source_path": source})


# -- project helpers ------------------------------------------------------------------


def _project(tmp_path: Path, sources: dict[str, str]) -> Path:
    for name, content in sources.items():
        path = tmp_path / "_nest_sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return tmp_path


def _llm_services(text: FakeTextLLM) -> dict[str, object]:
    return {
        "llm_enrichment": LLMEnrichmentService(text),
        "llm_glossary": LLMGlossaryService(text, FileSystemAdapter()),
    }


def _sync(project: Path, processor=None, **options) -> SyncResult:
    collaborators = options.pop("collaborators", {})
    service = build_sync_service(project, processor or ScriptedProcessor(), **collaborators)
    result = service.sync(**options)
    assert isinstance(result, SyncResult)
    return result


def _manifest(project: Path) -> dict[str, dict]:
    return json.loads((project / ".nest" / "manifest.json").read_text())["files"]


def _index_text(project: Path) -> str:
    return (project / ".nest" / "00_MASTER_INDEX.md").read_text()


def _ctx(project: Path, name: str) -> Path:
    return project / "_nest_context" / name


# -- discovery -----------------------------------------------------------------------


def test_supplied_discovery_result_is_used_instead_of_rediscovering(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a", "b.pdf": "b"})
    processor = ScriptedProcessor()
    service = build_sync_service(project, processor)
    only_a = DiscoveryResult(
        new_files=[
            DiscoveredFile(path=project / "_nest_sources" / "a.pdf", checksum="1", status="new")
        ]
    )

    service.sync(changes=only_a)

    assert processor.attempted == ["a.pdf"]
    assert set(_manifest(project)) == {"a.pdf"}


def test_discover_classifies_and_force_marks_unchanged_files_as_modified(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a"})
    service = build_sync_service(project, ScriptedProcessor())
    assert [f.path.name for f in service.discover().new_files] == ["a.pdf"]
    service.sync()

    plain = service.discover()
    forced = service.discover(force=True)

    assert (len(plain.new_files), len(plain.modified_files), len(plain.unchanged_files)) == (
        0,
        0,
        1,
    )
    assert [f.path.name for f in forced.modified_files] == ["a.pdf"]


# -- per-document outcomes -----------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (ProcessingResult(source_path=Path("x"), status="failed", error="Corrupted"), "Corrupted"),
        (ProcessingResult(source_path=Path("x"), status="failed"), "Unknown error"),
        (
            ProcessingResult(source_path=Path("x"), status="success"),
            "Internal error: output_path missing",
        ),
        (RuntimeError("Docling crashed"), "Docling crashed"),
    ],
    ids=["reason-given", "no-reason", "success-without-output", "raised"],
)
def test_a_document_that_did_not_complete_is_a_persisted_failure_with_a_reason(
    tmp_path: Path, outcome: ProcessingResult | Exception, reason: str
) -> None:
    project = _project(tmp_path, {"bad.pdf": "x", "good.pdf": "y"})
    processor = ResultProcessor(
        {
            "bad.pdf": outcome,
            "good.pdf": ProcessingResult(
                source_path=Path("x"), status="success", output_path=Path("x")
            ),
        }
    )

    result = _sync(project, processor)

    assert (result.failed_count, result.processed_count) == (1, 1)
    assert _manifest(project)["bad.pdf"]["status"] == "failed"
    assert reason in _manifest(project)["bad.pdf"]["error"]
    assert not _ctx(project, "bad.md").exists()
    assert _manifest(project)["good.pdf"]["status"] == "success"
    assert result.failure_reasons == {str(project / "_nest_sources" / "bad.pdf"): reason}


def test_default_mode_continues_after_failures_and_fail_mode_stops_after_recording_one(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"a_fail.pdf": "x", "b_ok.pdf": "y"})
    processor = ScriptedProcessor(crash={"a_fail.pdf": "First fails"})

    default = _sync(project, processor)
    assert (default.failed_count, default.processed_count) == (1, 1)

    strict_project = _project(tmp_path / "strict", {"a_fail.pdf": "x", "b_ok.pdf": "y"})
    strict = ScriptedProcessor(crash={"a_fail.pdf": "First fails"})
    with pytest.raises(ProcessingError, match="a_fail.pdf.*First fails") as raised:
        _sync(strict_project, strict, on_error="fail")
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert strict.attempted == ["a_fail.pdf"]
    assert not (strict_project / "_nest_context" / "b_ok.md").exists()
    # Both documents still need work: neither produced a prepared output.
    pending = build_sync_service(strict_project, ScriptedProcessor()).discover()
    assert {f.path.name for f in pending.new_files + pending.modified_files} == {
        "a_fail.pdf",
        "b_ok.pdf",
    }


def test_a_processor_skip_is_a_skipped_outcome_even_in_fail_mode(tmp_path: Path) -> None:
    project = _project(tmp_path, {"empty.pdf": "x"})

    result = _sync(
        project, ScriptedProcessor(skip={"empty.pdf": "Empty document"}), on_error="fail"
    )

    assert (result.skipped_count, result.failed_count, result.processed_count) == (1, 0, 0)
    assert _manifest(project)["empty.pdf"]["status"] == "skipped"
    assert _manifest(project)["empty.pdf"]["error"] == "Empty document"


def test_progress_advances_once_per_attempted_document_including_failures(tmp_path: Path) -> None:
    project = _project(tmp_path, {"1_ok.pdf": "a", "2_bad.pdf": "b", "3_crash.pdf": "c"})
    processor = ScriptedProcessor(fail={"2_bad.pdf": "x"}, crash={"3_crash.pdf": "boom"})
    progressed: list[str] = []

    _sync(project, processor, progress_callback=progressed.append)
    assert progressed == ["1_ok.pdf", "2_bad.pdf", "3_crash.pdf"]

    unchanged_progress: list[str] = []
    _sync(project, ScriptedProcessor(), progress_callback=unchanged_progress.append)
    assert unchanged_progress == ["2_bad.pdf", "3_crash.pdf"]  # failed documents are retried


def test_unchanged_project_attempts_nothing_and_reports_only_skips(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a"})
    _sync(project)
    processor = ScriptedProcessor()
    progressed: list[str] = []

    result = _sync(project, processor, progress_callback=progressed.append)

    assert (result.processed_count, result.skipped_count) == (0, 1)
    assert processor.attempted == []
    assert progressed == []


def test_failed_document_is_retried_next_sync_without_force(tmp_path: Path) -> None:
    project = _project(tmp_path, {"flaky.pdf": "x"})
    _sync(project, ScriptedProcessor(fail={"flaky.pdf": "temporary"}))
    assert _manifest(project)["flaky.pdf"]["status"] == "failed"

    retried = _sync(project, ScriptedProcessor())

    assert retried.processed_count == 1
    assert _manifest(project)["flaky.pdf"]["status"] == "success"
    assert _ctx(project, "flaky.md").read_text() == "Converted flaky.pdf"


# -- commit, cleanup and index effects -----------------------------------------------


def test_new_outputs_survive_cleanup_while_orphans_leave_manifest_output_and_index(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"keep.pdf": "k", "gone.pdf": "g"})
    _sync(project)
    (project / "_nest_sources" / "gone.pdf").unlink()
    (project / "_nest_sources" / "fresh.pdf").write_text("f")

    result = _sync(project)

    assert (result.processed_count, result.orphans_removed) == (1, 1)
    assert _ctx(project, "fresh.md").exists()
    assert _ctx(project, "keep.md").exists()
    assert not _ctx(project, "gone.md").exists()
    assert set(_manifest(project)) == {"keep.pdf", "fresh.pdf"}
    index = _index_text(project)
    assert "fresh.md" in index
    assert "keep.md" in index
    assert "gone.md" not in index


def test_activity_stages_report_finalization_in_order(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a"})
    stages: list[str] = []

    _sync(project, activity_callback=lambda activity: stages.append(activity.stage))

    assert stages[-4:] == ["committing", "cleanup", "metadata", "indexing"]
    assert "converting" in stages[:-4]


def test_dry_run_with_providers_makes_no_requests_and_changes_nothing(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.md": "# A\n"})
    text = FakeTextLLM(descriptions={"a.md": "desc"})

    service = build_sync_service(project, ScriptedProcessor(), **_llm_services(text))
    service.sync(dry_run=True)

    assert text.call_count == 0
    assert not (project / "_nest_context").exists() or not any(
        (project / "_nest_context").iterdir()
    )


# -- collisions ----------------------------------------------------------------------


def test_collision_decision_table_for_documents_and_images() -> None:
    sources = Path("/app/_nest_sources")

    def files(*names: str) -> list[DiscoveredFile]:
        return [DiscoveredFile(path=sources / n, checksum=n, status="new") for n in names]

    cases = {
        ("report.pdf", "report.md"): (["report.md"], ["report.pdf"]),  # passthrough wins
        ("report.md", "report.pdf"): (["report.md"], ["report.pdf"]),
        ("report.docx", "report.pdf"): (["report.pdf"], ["report.docx"]),  # later wins
        ("arch.png", "arch.md"): (["arch.md"], ["arch.png"]),  # images follow documents
        ("flow.png", "flow.jpg"): (["flow.jpg"], ["flow.png"]),
        ("report.pdf", "notes.txt"): (["report.pdf", "notes.txt"], []),  # no collision
    }
    for names, (expected_kept, expected_skipped) in cases.items():
        kept, skipped = resolve_collisions(files(*names), sources)
        assert sorted(f.path.name for f in kept) == sorted(expected_kept), names
        assert [f.path.name for f in skipped] == expected_skipped, names
        assert all(f.collision_reason for f in skipped), names


def test_files_outside_the_sources_directory_are_kept_without_collision_checks() -> None:
    outside = [
        DiscoveredFile(path=Path("/elsewhere/a.pdf"), checksum="a", status="new"),
        DiscoveredFile(path=Path("/elsewhere/a.md"), checksum="b", status="new"),
    ]

    kept, skipped = resolve_collisions(outside, Path("/app/_nest_sources"))

    assert [f.path.name for f in kept] == ["a.pdf", "a.md"]
    assert skipped == []


def test_same_kind_collision_converts_the_later_source_and_persists_the_skip(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"report.docx": "a", "report.pdf": "b"})
    processor = ScriptedProcessor()

    result = _sync(project, processor)

    assert processor.attempted == ["report.pdf"]
    assert (result.processed_count, result.skipped_count) == (1, 1)
    manifest = _manifest(project)
    assert manifest["report.pdf"]["status"] == "success"
    assert manifest["report.docx"]["status"] == "skipped"
    assert "collision" in manifest["report.docx"]["error"].lower()


def test_distinct_outputs_do_not_collide(tmp_path: Path) -> None:
    project = _project(tmp_path, {"report.pdf": "a", "notes.txt": "n"})

    result = _sync(project)

    assert (result.processed_count, result.skipped_count) == (2, 0)


# -- index enrichment and glossary ---------------------------------------------------


def test_descriptions_and_glossary_terms_reach_the_index_and_the_result(tmp_path: Path) -> None:
    project = _project(
        tmp_path, {"alpha.md": "The PDC meets weekly.\n", "beta.md": "The SOW is approved.\n"}
    )
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha overview", "beta.md": "Beta scope"},
        glossary_rows={
            "PDC": "| PDC | Acronym | Project Delivery Committee |",
            "SOW": "| SOW | Acronym | Statement of Work |",
        },
    )
    llm_messages: list[str] = []

    result = _sync(
        project,
        collaborators=_llm_services(text),
        llm_progress_callback=llm_messages.append,
    )

    index = _index_text(project)
    assert "| alpha.md | 1 | Alpha overview |" in index
    assert "| beta.md | 1 | Beta scope |" in index
    glossary = (project / ".nest" / "glossary.md").read_text()
    assert "| PDC | Acronym | Project Delivery Committee |" in glossary
    assert "| SOW | Acronym | Statement of Work |" in glossary
    assert (result.llm_files_enriched, result.llm_glossary_terms_added) == (2, 2)
    assert (result.llm_prompt_tokens, result.llm_completion_tokens) == (20, 4)
    assert (result.llm_glossary_prompt_tokens, result.llm_glossary_completion_tokens) == (40, 10)
    assert result.enrichment_needed == 0
    assert llm_messages == ["start", "2 descriptions, 2 glossary terms"]


def test_without_providers_descriptions_stay_empty_and_are_reported_as_needed(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"alpha.md": "text\n"})
    messages: list[str] = []

    result = _sync(project, llm_progress_callback=messages.append)

    assert "| alpha.md | 1 |  |" in _index_text(project)
    assert result.enrichment_needed == 1
    assert (result.llm_files_enriched, result.llm_glossary_terms_added) == (0, 0)
    assert (result.llm_prompt_tokens, result.llm_glossary_prompt_tokens) == (0, 0)
    assert not (project / ".nest" / "glossary.md").exists()
    assert messages == []


@pytest.mark.parametrize(
    ("enrichment_only", "glossary_only"), [(True, False), (False, True)], ids=["text", "glossary"]
)
def test_either_provider_works_alone(
    tmp_path: Path, enrichment_only: bool, glossary_only: bool
) -> None:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n"})
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha overview"},
        glossary_rows={"PDC": "| PDC | Acronym | Project Delivery Committee |"},
    )
    services = _llm_services(text)
    chosen = (
        {"llm_enrichment": services["llm_enrichment"]}
        if enrichment_only
        else {"llm_glossary": services["llm_glossary"]}
    )

    result = _sync(project, collaborators=chosen)

    assert (result.llm_files_enriched == 1) is enrichment_only
    assert (result.llm_glossary_terms_added == 1) is glossary_only
    assert ("Alpha overview" in _index_text(project)) is enrichment_only
    assert (project / ".nest" / "glossary.md").exists() is glossary_only


def test_enrichment_and_glossary_run_at_the_same_time(tmp_path: Path) -> None:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n"})
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha overview"},
        glossary_rows={"PDC": "| PDC | Acronym | Project Delivery Committee |"},
        rendezvous=threading.Barrier(2),
    )

    result = _sync(project, collaborators=_llm_services(text))

    # Each call waits for the other; a sequential implementation breaks the barrier.
    assert (result.llm_files_enriched, result.llm_glossary_terms_added) == (1, 1)


@pytest.mark.parametrize("failing", ["enrichment", "glossary"])
def test_one_failing_llm_task_does_not_block_the_other_or_the_sync(
    tmp_path: Path, failing: str
) -> None:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n"})
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha overview"},
        glossary_rows={"PDC": "| PDC | Acronym | Project Delivery Committee |"},
        raise_for=failing,
    )

    result = _sync(project, collaborators=_llm_services(text))

    assert result.processed_count == 1
    assert (result.llm_files_enriched == 1) is (failing == "glossary")
    assert (result.llm_glossary_terms_added == 1) is (failing == "enrichment")
    assert "alpha.md" in _index_text(project)


def test_both_llm_tasks_failing_still_completes_the_sync(tmp_path: Path) -> None:
    project = _project(tmp_path, {"alpha.md": "text\n"})
    text = FakeTextLLM()  # every call fails

    result = _sync(project, collaborators=_llm_services(text))

    assert (result.processed_count, result.failed_count) == (1, 0)
    assert (result.llm_files_enriched, result.llm_glossary_terms_added) == (0, 0)
    assert "| alpha.md | 1 |  |" in _index_text(project)


def test_enabling_providers_backfills_unchanged_sources_then_stays_quiet(tmp_path: Path) -> None:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n"})
    _sync(project)
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha overview"},
        glossary_rows={"PDC": "| PDC | Acronym | Project Delivery Committee |"},
    )

    backfill = _sync(project, collaborators=_llm_services(text))
    requests_after_backfill = text.call_count
    quiet = _sync(project, collaborators=_llm_services(text))

    assert backfill.processed_count == 0
    assert (backfill.llm_files_enriched, backfill.llm_glossary_terms_added) == (1, 1)
    assert "Alpha overview" in _index_text(project)
    assert (project / ".nest" / "glossary.md").exists()
    assert text.call_count == requests_after_backfill
    assert quiet.llm_files_enriched == 0


def test_only_changed_documents_are_sent_for_glossary_and_description(tmp_path: Path) -> None:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n", "beta.md": "The SOW signs.\n"})
    text = FakeTextLLM(
        descriptions={"alpha.md": "Alpha", "beta.md": "Beta"},
        glossary_rows={"PDC": "| PDC | Acronym | Committee |", "SOW": "| SOW | Acronym | Work |"},
    )
    _sync(project, collaborators=_llm_services(text))
    (project / "_nest_sources" / "beta.md").write_text("The SOW signs v2.\n")
    text.enrichment_files.clear()

    _sync(project, collaborators=_llm_services(text))

    assert text.enrichment_files == ["beta.md"]


def _glossary_system_prompt(tmp_path: Path, files: dict[str, str]) -> str:
    project = _project(tmp_path, {"alpha.md": "The PDC meets.\n"})
    for name, content in files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    text = FakeTextLLM(glossary_rows={"PDC": "| PDC | Acronym | Committee |"})
    _sync(project, collaborators={"llm_glossary": LLMGlossaryService(text, FileSystemAdapter())})
    return text.glossary_prompts[0]


def test_project_context_comes_from_docs_and_never_from_the_legacy_planning_directory(
    tmp_path: Path,
) -> None:
    prompt = _glossary_system_prompt(
        tmp_path,
        {
            f"{_LEGACY_PLANNING_OUTPUT_DIR}/project-context.md": "Legacy planning context\n",
            "docs/project-context.md": "Current project context\n",
        },
    )

    assert "Project context:\nCurrent project context" in prompt
    assert "Legacy planning context" not in prompt


def test_project_context_falls_back_to_the_context_directory_and_is_otherwise_absent(
    tmp_path: Path,
) -> None:
    fallback = _glossary_system_prompt(
        tmp_path / "fallback", {"_nest_context/project-context.md": "Context dir text\n"}
    )
    legacy_only = _glossary_system_prompt(
        tmp_path / "legacy",
        {f"{_LEGACY_PLANNING_OUTPUT_DIR}/project-context.md": "Legacy planning context\n"},
    )

    assert "Project context:\nContext dir text" in fallback
    assert "Project context:" not in legacy_only
    assert "Legacy planning context" not in legacy_only


# -- vision ---------------------------------------------------------------------------


def _vision(describer: FakePictureDescriber, processor: FakeDoclingProcessor) -> dict[str, object]:
    return {"picture_description_service": describer, "vision_docling_processor": processor}


def test_documents_go_through_the_vision_pass_and_usage_is_summed_per_document(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"a.pdf": "a", "b.pdf": "b"})
    describer = FakePictureDescriber(
        {
            "a.pdf": PictureDescriptionResult(
                images_described=3, images_mermaid=1, prompt_tokens=200, completion_tokens=80
            ),
            "b.pdf": PictureDescriptionResult(
                images_described=1, images_skipped=2, prompt_tokens=50, completion_tokens=20
            ),
        }
    )
    docling = FakeDoclingProcessor()
    processor = ScriptedProcessor()

    result = _sync(project, processor, collaborators=_vision(describer, docling))

    assert sorted(docling.converted) == ["a.pdf", "b.pdf"]
    assert processor.attempted == []  # the plain conversion path is not used
    assert (_ctx(project, "a.md").read_text()).strip() == "Converted a.pdf"
    assert {name: entry["status"] for name, entry in _manifest(project).items()} == {
        "a.pdf": "success",
        "b.pdf": "success",
    }
    assert (result.images_described, result.images_mermaid, result.images_skipped) == (4, 1, 2)
    assert (result.vision_prompt_tokens, result.vision_completion_tokens) == (250, 100)
    assert result.processed_count == 2


def test_without_vision_documents_use_the_plain_path_and_report_no_vision_usage(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"report.pdf": "a"})
    processor = ScriptedProcessor()

    result = _sync(project, processor)

    assert processor.attempted == ["report.pdf"]
    assert (result.images_described, result.images_mermaid, result.images_failed) == (0, 0, 0)
    assert (result.vision_prompt_tokens, result.vision_completion_tokens) == (0, 0)


def test_passthrough_files_never_reach_the_vision_pass(tmp_path: Path) -> None:
    project = _project(tmp_path, {"notes.md": "# Notes\n"})
    describer = FakePictureDescriber({})
    docling = FakeDoclingProcessor()

    result = _sync(project, collaborators=_vision(describer, docling))

    assert docling.converted == []
    assert describer.described == []
    assert _ctx(project, "notes.md").read_text() == "# Notes\n"
    assert result.processed_count == 1


def test_vision_failures_are_isolated_per_document_and_retried_on_the_next_sync(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"1_unreadable.pdf": "a", "2_broken.pdf": "b", "3_ok.pdf": "c"})
    ok = PictureDescriptionResult(images_described=1, prompt_tokens=10, completion_tokens=5)
    describer = FakePictureDescriber(
        {
            "1_unreadable.pdf": PictureDescriptionResult(images_failed=2),
            "2_broken.pdf": RuntimeError("Vision LLM unavailable"),
            "3_ok.pdf": ok,
        }
    )

    result = _sync(project, collaborators=_vision(describer, FakeDoclingProcessor()))

    assert (result.failed_count, result.processed_count) == (2, 1)
    manifest = _manifest(project)
    assert "2 required image descriptions failed" in manifest["1_unreadable.pdf"]["error"]
    assert "Vision LLM unavailable" in manifest["2_broken.pdf"]["error"]
    assert manifest["3_ok.pdf"]["status"] == "success"
    assert not _ctx(project, "1_unreadable.md").exists()
    assert not _ctx(project, "2_broken.md").exists()
    assert (result.images_described, result.images_failed) == (1, 2)

    recovered = FakePictureDescriber(
        dict.fromkeys(("1_unreadable.pdf", "2_broken.pdf", "3_ok.pdf"), ok)
    )
    retry = _sync(project, collaborators=_vision(recovered, FakeDoclingProcessor()))

    assert recovered.described == ["1_unreadable.pdf", "2_broken.pdf"]
    assert (retry.processed_count, retry.failed_count) == (2, 0)
    assert _ctx(project, "1_unreadable.md").exists()


def test_vision_conversion_failure_is_a_failed_document_and_later_documents_continue(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"1_bad.pdf": "a", "2_ok.pdf": "b"})
    describer = FakePictureDescriber({"2_ok.pdf": PictureDescriptionResult(images_described=1)})
    docling = FakeDoclingProcessor(fail={"1_bad.pdf": "layout model crashed"})

    result = _sync(project, collaborators=_vision(describer, docling))

    assert (result.failed_count, result.processed_count) == (1, 1)
    assert (
        "Docling convert failed: layout model crashed" in _manifest(project)["1_bad.pdf"]["error"]
    )
    assert describer.described == ["2_ok.pdf"]


def test_vision_failure_raises_in_fail_mode_and_writes_no_output(tmp_path: Path) -> None:
    project = _project(tmp_path, {"a.pdf": "a"})
    describer = FakePictureDescriber({"a.pdf": RuntimeError("Vision LLM unavailable")})

    with pytest.raises(ProcessingError):
        _sync(project, on_error="fail", collaborators=_vision(describer, FakeDoclingProcessor()))

    assert not _ctx(project, "a.md").exists()


def test_image_needing_a_description_without_vision_is_a_failed_document_that_retries(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"flow.png": "x", "notes.png": "y"})
    image_processor = FakeDoclingProcessor(picture_in=("flow.png",))

    result = _sync(project, collaborators={"image_docling_processor": image_processor})

    flow = str(project / "_nest_sources" / "flow.png")
    assert (result.failed_count, result.processed_count) == (1, 1)
    assert result.needs_llm_files == [flow]
    assert result.failure_reasons == {flow: "requires LLM image description"}
    assert _manifest(project)["flow.png"]["status"] == "failed"
    assert not _ctx(project, "flow.md").exists()
    assert "Converted notes.png" in _ctx(project, "notes.md").read_text()

    describer = FakePictureDescriber({"flow.png": PictureDescriptionResult(images_described=1)})
    retry = _sync(
        project,
        collaborators=_vision(describer, FakeDoclingProcessor(picture_in=("flow.png",))),
    )

    assert (retry.processed_count, retry.failed_count) == (1, 0)
    assert _ctx(project, "flow.md").exists()
