"""Live LLM canaries: the only tests that reach a real provider.

Exactly two exist, one text and one vision. They prove the deployed service
accepts Nest's requests and that its answers reach the prepared documents.
Everything else about LLM behavior is covered against the loopback provider.
They skip with a visible reason when NEST_LLM_API_KEY is absent (forks, dependabot).
"""

from pathlib import Path

import pytest

from .conftest import llm_env_vars, run_cli, skip_without_docling, skip_without_llm

_FIXTURES_DIR = Path(__file__).parent / "fixtures"

_PROJECT_NOTE = """\
# Alpha Project Overview

The Alpha Project is a cloud migration initiative led by the PDC (Project Delivery Committee).
Our SME team has identified 47 legacy systems requiring migration to Azure.
The SOW covers three phases: assessment, migration, and validation.
"""


@pytest.mark.e2e
@pytest.mark.timeout(300)
@skip_without_llm
def test_live_text_sync_writes_index_description_and_glossary(initialized_project: Path) -> None:
    project = initialized_project
    (project / "_nest_sources" / "overview.md").write_text(_PROJECT_NOTE, encoding="utf-8")

    result = run_cli(["sync"], cwd=project, env=llm_env_vars())

    assert result.exit_code == 0, result.stdout + result.stderr
    index = (project / ".nest" / "00_MASTER_INDEX.md").read_text(encoding="utf-8")
    row = next(line for line in index.splitlines() if line.startswith("| overview.md"))
    description = row.split("|")[-2].strip()
    assert description, row
    glossary = (project / ".nest" / "glossary.md").read_text(encoding="utf-8")
    rows = [line for line in glossary.splitlines() if line.startswith("|") and "---" not in line]
    assert len(rows) >= 2, glossary  # header plus at least one defined term
    assert "LLM tokens:" in result.stdout


@pytest.mark.e2e
@pytest.mark.timeout(600)
@skip_without_docling
@skip_without_llm
def test_live_vision_sync_puts_the_description_in_the_prepared_document(
    initialized_project: Path,
) -> None:
    """chart.png holds only a figure, so any prose in the output came from the vision model."""
    project = initialized_project
    (project / "_nest_sources" / "chart.png").write_bytes(
        (_FIXTURES_DIR / "chart.png").read_bytes()
    )

    result = run_cli(["sync"], cwd=project, timeout=500, env=llm_env_vars())

    assert result.exit_code == 0, result.stdout + result.stderr
    assert "Images described: 1" in result.stdout
    prepared = (project / "_nest_context" / "chart.md").read_text(encoding="utf-8")
    # The placeholder marks the picture region; the description follows it. The fixture
    # has no body text, so a sentence-length remainder can only be the model's answer.
    assert "<!-- image -->" in prepared
    description = prepared.replace("<!-- image -->", "").strip()
    assert len(description.split()) >= 10, prepared
    assert "LLM tokens:" in result.stdout
