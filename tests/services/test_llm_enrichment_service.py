"""Tests for LLMEnrichmentService through enrich()."""

from __future__ import annotations

from nest.core.models import FileMetadata, HeadingInfo, LLMCompletionResult
from nest.services.llm_enrichment_service import LLMEnrichmentService


class ScriptedProvider:
    """LLM provider returning scripted results keyed by file path in the prompt."""

    model_name = "scripted"

    def __init__(self, replies: dict[str, LLMCompletionResult | None]) -> None:
        self._replies = replies
        self.requested_paths: list[str] = []
        self.prompts: dict[str, str] = {}

    def complete(self, system_prompt: str, user_prompt: str) -> LLMCompletionResult | None:
        path = user_prompt.splitlines()[0].removeprefix("File: ")
        self.requested_paths.append(path)
        self.prompts[path] = user_prompt
        return self._replies[path]


def _file(path: str, content_hash: str = "h", **overrides: object) -> FileMetadata:
    fields: dict[str, object] = {
        "path": path,
        "content_hash": content_hash,
        "lines": 50,
        "headings": [],
        "first_paragraph": "",
        "table_columns": [],
    }
    fields.update(overrides)
    return FileMetadata(**fields)  # type: ignore[arg-type]


def _reply(text: str, prompt: int = 10, completion: int = 2) -> LLMCompletionResult:
    return LLMCompletionResult(text=text, prompt_tokens=prompt, completion_tokens=completion)


def test_enrich_requests_only_new_changed_or_undescribed_files() -> None:
    provider = ScriptedProvider(
        {
            "new.md": _reply("New file", 50, 5),
            "changed.md": _reply("Updated", 60, 8),
            "blank.md": _reply("Filled in", 1, 1),
            "nodesc.md": _reply("Added", 2, 2),
            "broken.md": None,
            "after.md": _reply("Still works", 3, 3),
        }
    )
    files = [
        _file("cached.md", "same"),
        _file("new.md"),
        _file("changed.md", "new-hash"),
        _file("blank.md", "same"),
        _file("nodesc.md", "same"),
        _file("broken.md"),
        _file("after.md"),
    ]

    result = LLMEnrichmentService(provider).enrich(
        files,
        old_descriptions={
            "cached.md": "Keep me",
            "changed.md": "Old text",
            "blank.md": "  ",
        },
        old_hints={
            "cached.md": "same",
            "changed.md": "old-hash",
            "blank.md": "same",
            "nodesc.md": "same",
        },
    )

    assert provider.requested_paths == [
        "new.md",
        "changed.md",
        "blank.md",
        "nodesc.md",
        "broken.md",
        "after.md",
    ]
    assert result.descriptions == {
        "new.md": "New file",
        "changed.md": "Updated",
        "blank.md": "Filled in",
        "nodesc.md": "Added",
        "broken.md": "",
        "after.md": "Still works",
    }
    assert (result.files_enriched, result.files_skipped, result.files_failed) == (5, 1, 1)
    assert (result.prompt_tokens, result.completion_tokens) == (116, 19)


def test_enrich_without_work_makes_no_requests_and_reports_zero_usage() -> None:
    provider = ScriptedProvider({})
    service = LLMEnrichmentService(provider)

    empty = service.enrich([], {}, {})
    cached = service.enrich([_file("a.md", "h1")], {"a.md": "Desc"}, {"a.md": "h1"})

    assert provider.requested_paths == []
    assert empty.descriptions == {}
    assert empty.prompt_tokens == 0
    assert cached.descriptions == {}
    assert cached.files_skipped == 1
    assert cached.prompt_tokens == cached.completion_tokens == 0


def test_enrich_sanitizes_replies_for_a_markdown_table_cell() -> None:
    provider = ScriptedProvider(
        {
            "pipes.md": _reply('"Alpha | Beta overview"'),
            "long.md": _reply(" ".join(f"word{i}" for i in range(20))),
            "lines.md": _reply("  'Line one\nLine two'  "),
        }
    )

    result = LLMEnrichmentService(provider).enrich(
        [_file("pipes.md"), _file("long.md"), _file("lines.md")], {}, {}
    )

    assert result.descriptions["pipes.md"] == "Alpha - Beta overview"
    assert result.descriptions["long.md"] == " ".join(f"word{i}" for i in range(10))
    assert result.descriptions["lines.md"] == "Line one Line two"


def test_enrich_prompt_carries_file_metadata_with_bounded_headings() -> None:
    provider = ScriptedProvider({"docs/big.md": _reply("d"), "data.csv": _reply("d")})
    headings = [HeadingInfo(level=1, text=f"H{i}") for i in range(8)]

    LLMEnrichmentService(provider).enrich(
        [
            _file(
                "docs/big.md",
                lines=142,
                headings=headings,
                first_paragraph="Agreement outline.",
            ),
            _file("data.csv", table_columns=["id", "name", "amount"]),
        ],
        {},
        {},
    )

    prompt = provider.prompts["docs/big.md"]
    assert "Lines: 142" in prompt
    assert "Headings: H0, H1, H2, H3, H4" in prompt
    assert "H5" not in prompt
    assert "Content preview: Agreement outline." in prompt
    assert "Table columns: id, name, amount" in provider.prompts["data.csv"]
    assert "Headings:" not in provider.prompts["data.csv"]
