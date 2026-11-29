"""Rendered sync summaries at a fixed-width real console, plus first-use marker transitions."""

from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from nest.core.models import SyncResult
from nest.core.paths import LEGACY_LLM_SEEN_MARKER, LLM_SEEN_MARKER, NEST_META_DIR
from nest.ui.sync import display_sync_summary

ERROR_LOG = Path("/proj/.nest/errors.log")


def _render(result: SyncResult, **options: object) -> str:
    buffer = StringIO()
    console = Console(file=buffer, width=100, force_terminal=False, color_system=None)
    display_sync_summary(result, console, ERROR_LOG, **options)  # type: ignore[arg-type]
    return buffer.getvalue()


def test_populated_summary_reports_each_llm_activity_and_one_combined_token_total() -> None:
    result = SyncResult(
        llm_prompt_tokens=200,
        llm_completion_tokens=50,
        llm_glossary_prompt_tokens=100,
        llm_glossary_completion_tokens=25,
        vision_prompt_tokens=100,
        vision_completion_tokens=50,
        llm_files_enriched=4,
        llm_glossary_terms_added=5,
        images_described=3,
        images_mermaid=1,
        images_skipped=2,
        images_failed=1,
    )

    output = _render(result)

    assert output.count("LLM tokens:") == 1
    assert "LLM tokens:    525 (prompt: 400, completion: 125)" in output
    assert "LLM enriched:  4 descriptions" in output
    assert "LLM glossary:  5 terms defined" in output
    assert "Images described: 3 (1 as Mermaid diagrams)" in output
    assert "Images skipped:  2 (logos/signatures)" in output
    assert "Image descriptions failed: 1" in output


def test_empty_summary_suppresses_every_optional_section() -> None:
    output = _render(SyncResult())

    for label in (
        "LLM tokens:",
        "LLM enriched:",
        "LLM glossary:",
        "Images described:",
        "Images skipped:",
        "Image descriptions failed:",
        "LLM:",
        "User-curated:",
    ):
        assert label not in output
    assert "Processed: 0 files" in output
    assert "Index updated: .nest/00_MASTER_INDEX.md" in output


def test_vision_only_usage_shows_tokens_without_text_enrichment_lines() -> None:
    output = _render(
        SyncResult(vision_prompt_tokens=100, vision_completion_tokens=50, images_described=5)
    )

    assert "LLM tokens:    150 (prompt: 100, completion: 50)" in output
    assert "Images described: 5\n" in output
    assert "LLM enriched:" not in output
    assert "LLM glossary:" not in output


def test_counts_failures_orphans_and_user_curated_files() -> None:
    removed = _render(
        SyncResult(
            processed_count=3,
            skipped_count=4,
            failed_count=1,
            failure_reasons={"/proj/_nest_sources/[draft] bad.pdf": "Docling convert failed"},
            orphans_removed=2,
            user_curated_count=5,
        ),
        project_root=Path("/proj"),
    )
    kept = _render(SyncResult(orphans_detected=2, skipped_orphan_cleanup=True))

    assert "Processed: 3 files" in removed
    assert "Skipped:   4 unchanged" in removed
    assert "Failed:    1 (see .nest/errors.log)" in removed
    assert "_nest_sources/[draft] bad.pdf: Docling convert failed" in removed
    assert "Orphans:   2 removed" in removed
    assert "User-curated: 5 preserved" in removed
    assert "Orphans:   2 detected (not removed)" in kept


@pytest.mark.parametrize(
    ("note", "expected_guidance", "absent_guidance"),
    [
        (
            "not configured (run 'nest config llm' or set NEST_LLM_API_KEY)",
            "Run 'nest config llm' or set NEST_LLM_API_KEY, then run 'nest sync' again",
            "without --no-llm",
        ),
        ("disabled (--no-llm)", "Run 'nest sync' again without --no-llm", "nest config llm' or"),
    ],
    ids=["unconfigured", "disabled"],
)
def test_images_needing_an_llm_list_relative_paths_with_guidance_for_the_cause(
    note: str, expected_guidance: str, absent_guidance: str
) -> None:
    sources = ["/proj/_nest_sources/flow.png", "/proj/_nest_sources/arch.jpg"]
    result = SyncResult(
        failed_count=2,
        failure_reasons=dict.fromkeys(sources, "requires LLM image description"),
        needs_llm_files=sources,
    )

    output = _render(result, llm_status_note=note, project_root=Path("/proj"))

    assert "2 image files need LLM image descriptions and were not processed" in output
    assert "_nest_sources/flow.png\n" in output
    assert "_nest_sources/arch.jpg\n" in output
    assert expected_guidance in output
    assert absent_guidance not in output.split("Index updated")[0]
    assert f"LLM:           {note}" in output


def test_no_needs_llm_block_for_ordinary_failures() -> None:
    result = SyncResult(
        failed_count=1, failure_reasons={"/proj/_nest_sources/bad.pdf": "Docling convert failed"}
    )

    assert "need LLM image description" not in _render(result, project_root=Path("/proj"))


@pytest.mark.parametrize(
    "usage",
    [
        {"llm_files_enriched": 2, "llm_prompt_tokens": 100},
        {"images_described": 3, "vision_prompt_tokens": 100},
    ],
    ids=["text-enrichment", "vision"],
)
def test_first_use_message_is_shown_once_then_suppressed(
    tmp_path: Path, usage: dict[str, int]
) -> None:
    (tmp_path / NEST_META_DIR).mkdir()
    options = {"llm_detected_key": "NEST_LLM_API_KEY", "project_root": tmp_path}

    first = _render(SyncResult(**usage), **options)
    second = _render(SyncResult(**usage), **options)

    assert "LLM enrichment enabled (found NEST_LLM_API_KEY)" in first
    assert "nest config llm" in first
    assert (tmp_path / NEST_META_DIR / LLM_SEEN_MARKER).is_file()
    assert "LLM enrichment enabled" not in second


def test_legacy_seen_marker_suppresses_message_and_is_renamed(tmp_path: Path) -> None:
    meta = tmp_path / NEST_META_DIR
    meta.mkdir()
    (meta / LEGACY_LLM_SEEN_MARKER).touch()

    output = _render(
        SyncResult(llm_files_enriched=2, llm_prompt_tokens=100),
        llm_detected_key="NEST_LLM_API_KEY",
        project_root=tmp_path,
    )

    assert "LLM enrichment enabled" not in output
    assert (meta / LLM_SEEN_MARKER).exists()
    assert not (meta / LEGACY_LLM_SEEN_MARKER).exists()


def test_no_marker_is_created_without_llm_use(tmp_path: Path) -> None:
    (tmp_path / NEST_META_DIR).mkdir()

    output = _render(SyncResult(), llm_detected_key="NEST_LLM_API_KEY", project_root=tmp_path)

    assert "LLM enrichment enabled" not in output
    assert not (tmp_path / NEST_META_DIR / LLM_SEEN_MARKER).exists()
