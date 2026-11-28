"""Tests for LLMGlossaryService.generate() against real files."""

from __future__ import annotations

from pathlib import Path

from nest.adapters.filesystem import FileSystemAdapter
from nest.core.models import LLMCompletionResult
from nest.services.llm_glossary_service import DEFAULT_MAX_CHARS, LLMGlossaryService


class QueuedProvider:
    """LLM provider returning queued replies in call order and recording requests."""

    model_name = "queued"

    def __init__(self, *replies: LLMCompletionResult | None) -> None:
        self._replies = list(replies)
        self.requests: list[tuple[str, str]] = []

    def complete(self, system_prompt: str, user_prompt: str) -> LLMCompletionResult | None:
        self.requests.append((system_prompt, user_prompt))
        return self._replies.pop(0)


def _rows(*rows: str, prompt: int = 10, completion: int = 2) -> LLMCompletionResult:
    return LLMCompletionResult(
        text="\n".join(rows), prompt_tokens=prompt, completion_tokens=completion
    )


def _document(tmp_path: Path, name: str, content: str) -> Path:
    context = tmp_path / "_nest_context"
    context.mkdir(exist_ok=True)
    path = context / name
    path.write_text(content, encoding="utf-8")
    return path


def _generate(tmp_path: Path, provider: QueuedProvider, files: list[Path], **kwargs: str | None):
    service = LLMGlossaryService(llm_provider=provider, filesystem=FileSystemAdapter())
    glossary = tmp_path / ".nest" / "glossary.md"
    glossary.parent.mkdir(exist_ok=True)
    result = service.generate(files, tmp_path / "_nest_context", glossary, **kwargs)
    return result, glossary


def _terms(glossary: Path) -> list[tuple[str, str, str]]:
    table = []
    for line in glossary.read_text(encoding="utf-8").splitlines():
        cols = [c.strip() for c in line.split("|")]
        if line.startswith("|") and cols[1] not in ("Term",) and not cols[1].startswith("--"):
            table.append((cols[1], cols[2], cols[3]))
    return table


def test_generate_merges_terms_across_files_and_keeps_human_definitions(tmp_path):
    glossary_dir = tmp_path / ".nest"
    glossary_dir.mkdir()
    (glossary_dir / "glossary.md").write_text(
        "# Project Glossary\n\n<!-- nest:glossary-start -->\n"
        "| Term | Category | Definition |\n|------|----------|------------|\n"
        "| Charlie | Domain Term | Human-written definition. |\n"
        "| pdc | Acronym | Edited by a person. |\n"
        "<!-- nest:glossary-end -->\n",
        encoding="utf-8",
    )
    a = _document(tmp_path, "a.md", "PDC and Echo")
    b = _document(tmp_path, "b.md", "Echo again, Alpha, Widget")
    provider = QueuedProvider(
        _rows(
            "| Term | Category | Definition |",
            "|------|----------|------------|",
            "| PDC | Acronym | Generated, should be skipped. |",
            "| Echo | Organization | First definition. |",
            prompt=50,
            completion=5,
        ),
        _rows(
            "| Echo | Organization | Second definition. |",
            "| Alpha | NotACategory | Alpha def. |",
            "| Widget | Product/Platform | Widget def. |",
            prompt=60,
            completion=8,
        ),
    )

    result, glossary = _generate(tmp_path, provider, [a, b])

    assert _terms(glossary) == [
        ("Alpha", "Domain Term", "Alpha def."),
        ("Charlie", "Domain Term", "Human-written definition."),
        ("Echo", "Organization", "First definition."),
        ("pdc", "Acronym", "Edited by a person."),
        ("Widget", "Product/Platform", "Widget def."),
    ]
    assert glossary.read_text(encoding="utf-8").startswith("# Project Glossary")
    assert (result.terms_added, result.terms_skipped_existing) == (3, 2)
    assert (result.prompt_tokens, result.completion_tokens) == (110, 13)
    assert (result.files_processed, result.chunks_processed) == (2, 2)
    assert [request[1] for request in provider.requests] == ["PDC and Echo", b.read_text()]


def test_generate_ignores_malformed_rows_and_continues_after_failed_request(tmp_path):
    failing = _document(tmp_path, "fail.md", "Will fail.")
    noisy = _document(tmp_path, "noisy.md", "Noisy.")
    provider = QueuedProvider(
        None,
        _rows("random text", "| Missing columns |", "| ACME | Organization | The client. |"),
    )

    result, glossary = _generate(tmp_path, provider, [failing, noisy])

    assert _terms(glossary) == [("ACME", "Organization", "The client.")]
    assert (result.terms_failed, result.terms_added) == (1, 1)


def test_generate_sends_project_context_and_skips_blank_documents(tmp_path):
    blank = _document(tmp_path, "blank.md", "   \n")
    real = _document(tmp_path, "real.md", "Content")
    provider = QueuedProvider(_rows("| PDC | Acronym | Def. |"))

    result, _ = _generate(
        tmp_path, provider, [blank, real], project_context="This is a billing project."
    )

    assert len(provider.requests) == 1
    assert "This is a billing project." in provider.requests[0][0]
    assert "{PROJECT_CONTEXT_BLOCK}" not in provider.requests[0][0]
    assert result.files_processed == 2


def test_generate_splits_large_documents_on_paragraph_boundaries(tmp_path):
    half = DEFAULT_MAX_CHARS // 2 + 1000
    first, second = "A" * half, "B" * half
    big = _document(tmp_path, "big.md", f"{first}\n\n{second}")
    provider = QueuedProvider(
        _rows("| PDC | Acronym | Chunk one def. |"),
        _rows("| PDC | Acronym | Chunk two def. |", "| ACME | Organization | Chunk two. |"),
    )

    result, glossary = _generate(tmp_path, provider, [big])

    assert [request[1] for request in provider.requests] == [first, second]
    assert all(len(request[1]) <= DEFAULT_MAX_CHARS for request in provider.requests)
    assert _terms(glossary) == [
        ("ACME", "Organization", "Chunk two."),
        ("PDC", "Acronym", "Chunk one def."),
    ]
    assert (result.chunks_processed, result.files_processed) == (2, 1)
    assert (result.terms_added, result.terms_skipped_existing) == (2, 1)


def test_generate_sends_an_oversized_indivisible_paragraph_whole(tmp_path):
    huge = "X" * (DEFAULT_MAX_CHARS + 500)
    document = _document(tmp_path, "huge.md", f"short\n\n{huge}\n\nlast")
    provider = QueuedProvider(_rows(), _rows(), _rows())

    _generate(tmp_path, provider, [document])

    sent = [request[1] for request in provider.requests]
    assert any(huge in chunk for chunk in sent)
    assert "".join(chunk.replace("\n\n", "") for chunk in sent) == f"short{huge}last"


def test_generate_with_nothing_to_do_makes_no_requests_and_writes_nothing(tmp_path):
    provider = QueuedProvider()

    result, glossary = _generate(tmp_path, provider, [])

    assert provider.requests == []
    assert result.files_processed == 0
    assert not glossary.exists()


def test_generate_writes_empty_glossary_when_no_terms_found(tmp_path):
    document = _document(tmp_path, "doc.md", "Nothing notable.")
    provider = QueuedProvider(_rows("no terms here"))

    result, glossary = _generate(tmp_path, provider, [document])

    assert result.terms_added == 0
    text = glossary.read_text(encoding="utf-8")
    assert "<!-- nest:glossary-start -->" in text
    assert "<!-- nest:glossary-end -->" in text
    assert _terms(glossary) == []
