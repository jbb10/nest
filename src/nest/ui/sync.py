"""Sync completion summary, separate from the sync command wiring."""

from __future__ import annotations

from pathlib import Path

from rich.console import Console

from nest.core.models import SyncResult
from nest.core.paths import (
    ERROR_LOG_FILENAME,
    LEGACY_LLM_SEEN_MARKER,
    LLM_SEEN_MARKER,
    NEST_META_DIR,
)
from nest.ui.messages import LLM_DISABLED_NOTE, display_path, error, print_needs_llm_block, success


def display_sync_summary(
    result: SyncResult,
    console: Console,
    error_log_path: Path,
    llm_detected_key: str = "",
    llm_status_note: str = "",
    project_root: Path | None = None,
    has_warnings: bool = False,
) -> None:
    """Display sync completion summary.

    Shows:
    ✓ Sync complete

      Processed: 15 files
      Skipped:   32 unchanged
      Failed:    2 (see .nest/errors.log)
      Orphans:   3 removed



    Args:
        result: SyncResult from sync with all counts.
        console: Rich console for output.
        error_log_path: Path to error log file.
        llm_detected_key: Name of the env var that triggered LLM (e.g., ``"OPENAI_API_KEY"``).
        llm_status_note: Optional human-readable LLM status note for disabled or unconfigured cases.
        project_root: Project root directory for marker file operations.
    """
    if result.failed_count:
        error("Sync finished with failures")
    elif has_warnings:
        console.print("Sync complete with warnings", style="yellow")
    else:
        success("Sync complete")
    console.print()

    # Show processing counts
    console.print(f"  Processed: {result.processed_count} files")
    console.print(f"  Skipped:   {result.skipped_count} unchanged")

    # Show failed count with error log reference
    if result.failed_count > 0:
        log_relative = f"{NEST_META_DIR}/{ERROR_LOG_FILENAME}"
        console.print(f"  Failed:    {result.failed_count} (see {log_relative})")
    else:
        console.print(f"  Failed:    {result.failed_count}")
    for source, reason in result.failure_reasons.items():
        console.print(f"    {display_path(Path(source), project_root)}: {reason}", markup=False)
    print_needs_llm_block(
        console,
        [display_path(Path(source), project_root) for source in result.needs_llm_files],
        llm_disabled=llm_status_note == LLM_DISABLED_NOTE,
        command="nest sync",
    )

    # Show orphan info
    if result.orphans_removed > 0:
        console.print(f"  Orphans:   {result.orphans_removed} removed")
    elif result.skipped_orphan_cleanup and result.orphans_detected > 0:
        console.print(f"  Orphans:   {result.orphans_detected} detected (not removed)")
    else:
        console.print(f"  Orphans:   {result.orphans_detected} detected")

    # Show user-curated file count
    if result.user_curated_count > 0:
        console.print(f"  User-curated: {result.user_curated_count} preserved")

    console.print()
    console.print("  Index updated: .nest/00_MASTER_INDEX.md")

    if llm_status_note:
        console.print(f"  LLM:           {llm_status_note}")

    # Aggregated LLM token display
    total_prompt = (
        result.llm_prompt_tokens + result.llm_glossary_prompt_tokens + result.vision_prompt_tokens
    )
    total_completion = (
        result.llm_completion_tokens
        + result.llm_glossary_completion_tokens
        + result.vision_completion_tokens
    )
    total_tokens = total_prompt + total_completion

    if total_tokens > 0:
        console.print(
            f"  LLM tokens:    {total_tokens:,} "
            f"(prompt: {total_prompt:,}, completion: {total_completion:,})"
        )

    # Show LLM activity counts (enrichment + glossary) on separate detail lines
    if result.llm_files_enriched > 0:
        console.print(f"  LLM enriched:  {result.llm_files_enriched} descriptions")

    if result.llm_glossary_terms_added > 0:
        console.print(f"  LLM glossary:  {result.llm_glossary_terms_added} terms defined")

    # Show image description counts
    if result.images_described > 0:
        mermaid_note = (
            f" ({result.images_mermaid} as Mermaid diagrams)" if result.images_mermaid > 0 else ""
        )
        console.print(f"  Images described: {result.images_described}{mermaid_note}")
    if result.images_skipped > 0:
        console.print(f"  Images skipped:  {result.images_skipped} (logos/signatures)")
    if result.images_failed > 0:
        console.print(f"  Image descriptions failed: {result.images_failed}")

    # First-run LLM discovery message
    llm_was_used = (
        result.llm_files_enriched > 0
        or result.llm_glossary_terms_added > 0
        or (result.llm_prompt_tokens + result.llm_glossary_prompt_tokens) > 0
        or result.images_described > 0
        or result.vision_prompt_tokens > 0
    )

    if llm_was_used and llm_detected_key and project_root is not None:
        meta_dir = project_root / NEST_META_DIR
        llm_marker = meta_dir / LLM_SEEN_MARKER
        legacy_marker = meta_dir / LEGACY_LLM_SEEN_MARKER
        if legacy_marker.exists() and not llm_marker.exists():
            legacy_marker.rename(llm_marker)
        if not llm_marker.exists():
            console.print()
            console.print(f"  🤖 LLM enrichment enabled (found {llm_detected_key})")
            console.print(
                "  💡 Run 'nest config llm' to change LLM settings. Use --no-llm to skip."
            )
            # Create marker file
            llm_marker.touch()
