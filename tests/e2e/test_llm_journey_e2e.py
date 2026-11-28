"""LLM enrichment lifecycle through the real CLI and a validating loopback provider.

One journey owns configured ``--no-llm`` -> enabled -> unchanged for index
descriptions and the glossary. Passthrough sources keep it free of Docling inference.
"""

from pathlib import Path

import pytest

from support.loopback_llm import USAGE_BY_KIND, LoopbackLLMServer

from .conftest import CLIResult, run_cli

_OVERVIEW = """\
# Alpha Project Overview

The Alpha Project is a cloud migration initiative led by the PDC (Project Delivery Committee).
The SOW covers three phases: assessment, migration, and validation.
"""

_NOTES = """\
Q3 Planning Meeting Notes

The SOW amendment for Phase 2 was approved by the PDC.
"""

_INDEX_START = "<!-- nest:index-table-start -->"
_INDEX_END = "<!-- nest:index-table-end -->"
_GLOSSARY_START = "<!-- nest:glossary-start -->"
_GLOSSARY_END = "<!-- nest:glossary-end -->"


def _index_descriptions(project: Path) -> dict[str, str]:
    """Description cell by file name; the generated timestamp outside the table is ignored."""
    content = (project / ".nest" / "00_MASTER_INDEX.md").read_text(encoding="utf-8")
    table = content[content.index(_INDEX_START) : content.index(_INDEX_END)]
    descriptions: dict[str, str] = {}
    for line in table.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if not line.startswith("|") or len(cells) < 5:
            continue
        if cells[1].lower() == "file" or set(cells[1]) == {"-"}:
            continue
        descriptions[cells[1]] = cells[-2]
    return descriptions


def _glossary_rows(project: Path) -> list[list[str]]:
    content = (project / ".nest" / "glossary.md").read_text(encoding="utf-8")
    section = content[content.index(_GLOSSARY_START) : content.index(_GLOSSARY_END)]
    rows = [
        [cell.strip() for cell in line.split("|")[1:-1]]
        for line in section.splitlines()
        if line.startswith("|")
    ]
    return [row for row in rows if row[0] != "Term" and set(row[0]) != {"-"}]


def _token_line(result: CLIResult) -> str:
    [line] = [line for line in result.stdout.splitlines() if "LLM tokens:" in line]
    return line.strip()


@pytest.mark.e2e
@pytest.mark.timeout(300)
def test_enabling_the_llm_backfills_descriptions_and_glossary_then_goes_quiet(
    initialized_project: Path,
) -> None:
    """Configured --no-llm, then enabled, then unchanged: requests only when they are due."""
    project = initialized_project
    (project / "_nest_sources" / "overview.md").write_text(_OVERVIEW, encoding="utf-8")
    (project / "_nest_sources" / "notes.txt").write_text(_NOTES, encoding="utf-8")

    with LoopbackLLMServer() as server:
        env = server.env_vars()

        disabled = run_cli(["sync", "--no-llm"], cwd=project, env=env)

        assert disabled.exit_code == 0, disabled.stdout + disabled.stderr
        assert server.call_count == 0
        assert _index_descriptions(project) == {"overview.md": "", "notes.txt": ""}
        assert not (project / ".nest" / "glossary.md").exists()
        assert "LLM tokens:" not in disabled.stdout

        enabled = run_cli(["sync"], cwd=project, env=env)

        assert enabled.exit_code == 0, enabled.stdout + enabled.stderr
        assert server.count("vision") == 0
        assert server.count("text") == 2
        descriptions = _index_descriptions(project)
        assert descriptions == {
            "overview.md": "Loopback summary of overview.md",
            "notes.txt": "Loopback summary of notes.txt",
        }
        assert _glossary_rows(project) == [
            ["PDC", "Acronym", "Project Delivery Committee"],
            ["SOW", "Acronym", "Statement of Work"],
        ]
        text_prompt, text_completion = USAGE_BY_KIND["text"]
        gloss_prompt, gloss_completion = USAGE_BY_KIND["glossary"]
        prompt = 2 * text_prompt + server.count("glossary") * gloss_prompt
        completion = 2 * text_completion + server.count("glossary") * gloss_completion
        assert _token_line(enabled) == (
            f"LLM tokens:    {prompt + completion:,} "
            f"(prompt: {prompt:,}, completion: {completion:,})"
        )
        assert "LLM enrichment enabled" in enabled.stdout

        requests_before_third = server.call_count
        glossary_before = _glossary_rows(project)

        unchanged = run_cli(["sync"], cwd=project, env=env)

        assert unchanged.exit_code == 0, unchanged.stdout + unchanged.stderr
        assert server.call_count == requests_before_third
        assert "LLM tokens:" not in unchanged.stdout
        assert _index_descriptions(project) == descriptions
        assert _glossary_rows(project) == glossary_before


@pytest.mark.e2e
@pytest.mark.timeout(300)
def test_enabling_the_llm_after_a_sync_without_credentials_backfills(
    initialized_project: Path,
) -> None:
    """A sync with no key records the sources; adding a key later still enriches them."""
    project = initialized_project
    (project / "_nest_sources" / "overview.md").write_text(_OVERVIEW, encoding="utf-8")

    unconfigured = run_cli(["sync"], cwd=project)

    assert unconfigured.exit_code == 0, unconfigured.stdout + unconfigured.stderr
    assert "not configured" in unconfigured.stdout.lower()
    assert _index_descriptions(project) == {"overview.md": ""}
    assert not (project / ".nest" / "glossary.md").exists()

    with LoopbackLLMServer() as server:
        configured = run_cli(["sync"], cwd=project, env=server.env_vars())

        assert configured.exit_code == 0, configured.stdout + configured.stderr
        assert server.count("text") == 1
        assert server.count("glossary") >= 1
    assert _index_descriptions(project) == {"overview.md": "Loopback summary of overview.md"}
    assert len(_glossary_rows(project)) == 2
