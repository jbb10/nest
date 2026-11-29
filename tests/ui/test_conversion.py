"""Rendered conversion summaries at a fixed-width real console."""

from io import StringIO
from pathlib import Path

from rich.console import Console

from nest.core.models import ConvertFailure, ConvertResult, ConvertSkip
from nest.ui.conversion import display_convert_summary

ROOT = Path("/tmp/docs")


def _result(**overrides: object) -> ConvertResult:
    fields: dict[str, object] = {
        "root": ROOT,
        "processed_count": 2,
        "skipped_count": 0,
        "failed_count": 0,
        "skips": [],
        "failures": [],
    }
    fields.update(overrides)
    return ConvertResult.model_validate(fields)


def _render(result: ConvertResult, note: str = "", **options: bool) -> str:
    buffer = StringIO()
    console = Console(file=buffer, width=100, force_terminal=False, color_system=None)
    display_convert_summary(result, console, note, **options)
    return buffer.getvalue()


def test_summary_shows_counts_with_singular_and_plural_nouns() -> None:
    assert "Converted: 2 files" in _render(_result())
    one = _render(_result(processed_count=1, skipped_count=1, failed_count=0))
    assert "Converted: 1 file\n" in one
    assert "Skipped:   1" in one
    assert "Failed:    0" in one
    assert "Convert complete" in one


def test_summary_groups_routine_skips_and_verbose_lists_each_path_with_reason() -> None:
    result = _result(
        skipped_count=3,
        skips=[
            ConvertSkip(path=ROOT / "report.pdf", reason="Output already exists"),
            ConvertSkip(path=ROOT / "sub" / "notes.txt", reason="Text file; left in place"),
            ConvertSkip(path=ROOT / "odd.bin", reason="Unsupported thing"),
        ],
    )

    quiet = _render(result)
    verbose = _render(result, verbose=True)

    assert "Outputs already present: 1" in quiet
    assert "Text files left in place: 1" in quiet
    assert "report.pdf" not in quiet
    assert "odd.bin: Unsupported thing" in quiet
    assert "report.pdf: Output already exists" in verbose
    assert "sub/notes.txt: Text file; left in place" in verbose


def test_summary_without_skips_has_no_skip_section() -> None:
    assert "Skipped files:" not in _render(_result(), verbose=True)


def test_failures_are_listed_with_reasons_and_literal_bracketed_paths() -> None:
    result = _result(
        failed_count=1,
        failures=[
            ConvertFailure(path=ROOT / "[draft] corrupt.pdf", reason="Docling convert failed")
        ],
    )

    output = _render(result)

    assert "Convert finished with failures" in output
    assert "Failed files:" in output
    assert "[draft] corrupt.pdf: Docling convert failed" in output


def test_warnings_change_the_headline_of_a_clean_run() -> None:
    assert "Convert complete with warnings" in _render(_result(), has_warnings=True)


def test_images_needing_an_llm_get_guidance_matching_why_the_llm_is_unavailable() -> None:
    result = _result(
        failed_count=1,
        failures=[
            ConvertFailure(
                path=ROOT / "flow.png", reason="requires LLM image description", kind="needs_llm"
            )
        ],
    )

    unconfigured = _render(result, "not configured (run 'nest config llm' or set NEST_LLM_API_KEY)")
    disabled = _render(result, "disabled (--no-llm)")

    assert "1 image file needs an LLM image description and was not processed" in unconfigured
    assert "flow.png" in unconfigured
    assert "nest config llm" in unconfigured
    assert "then run 'nest convert' again" in unconfigured
    assert "Run 'nest convert' again without --no-llm" in disabled
    assert "nest config llm" not in disabled.split("LLM:")[0]


def test_llm_status_and_usage_are_shown_only_when_present() -> None:
    quiet = _render(_result())
    busy = _render(
        _result(
            images_described=2,
            images_skipped=1,
            images_failed=1,
            pages_transcribed=3,
            vision_prompt_tokens=1000,
            vision_completion_tokens=234,
        ),
        "enabled",
    )

    for label in ("Images described", "Images skipped", "Pages transcribed", "LLM tokens"):
        assert label not in quiet
    assert "LLM: enabled" in busy
    assert "Images described: 2" in busy
    assert "Images skipped:  1 (logos/signatures)" in busy
    assert "Image descriptions failed: 1" in busy
    assert "Pages transcribed by the LLM: 3" in busy
    assert "LLM tokens: 1,234 (prompt: 1,000, completion: 234)" in busy
