"""Tests for the VS Code agent writer on real files."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nest.adapters.filesystem import FileSystemAdapter
from nest.agents.vscode_writer import VSCodeAgentWriter
from nest.core.paths import AGENT_FILES

_SUBAGENT_FILES = [name for name in AGENT_FILES if name != "nest.agent.md"]


def _frontmatter(text: str) -> dict[str, str]:
    """Parse the flat ``key: value`` YAML frontmatter of an agent file."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "agent file has no frontmatter"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


@pytest.fixture
def writer() -> VSCodeAgentWriter:
    return VSCodeAgentWriter(filesystem=FileSystemAdapter())


class TestRenderedAgents:
    def test_coordinator_delegates_to_exactly_the_subagents(
        self, writer: VSCodeAgentWriter
    ) -> None:
        rendered = writer.render_all()

        assert set(rendered) == set(AGENT_FILES)
        coordinator = _frontmatter(rendered["nest.agent.md"])
        assert coordinator["name"] == "nest-master-coordinator"
        listed = set(re.findall(r"'([^']+)'", coordinator["agents"]))
        subagent_names = {_frontmatter(rendered[name])["name"] for name in _SUBAGENT_FILES}
        assert listed == subagent_names
        assert len(subagent_names) == len(_SUBAGENT_FILES)

    @pytest.mark.parametrize("filename", _SUBAGENT_FILES)
    def test_subagents_are_not_user_invocable(
        self, writer: VSCodeAgentWriter, filename: str
    ) -> None:
        assert _frontmatter(writer.render_all()[filename])["user-invocable"] == "false"

    @pytest.mark.parametrize("filename", AGENT_FILES)
    def test_every_agent_points_at_index_glossary_and_cites_sources(
        self, writer: VSCodeAgentWriter, filename: str
    ) -> None:
        text = writer.render_all()[filename]

        assert ".nest/00_MASTER_INDEX.md" in text
        assert ".nest/glossary.md" in text
        assert "cite" in text.lower() or "citation" in text.lower()
        assert "{{" not in text
        assert "}}" not in text
        assert "{%" not in text

    def test_coordinator_reads_context_folder(self, writer: VSCodeAgentWriter) -> None:
        assert "_nest_context/" in writer.render_all()["nest.agent.md"]


class TestWriting:
    def test_render_returns_the_coordinator_without_writing(
        self, writer: VSCodeAgentWriter, tmp_path: Path
    ) -> None:
        rendered = writer.render()

        assert rendered == writer.render_all()["nest.agent.md"]
        assert list(tmp_path.iterdir()) == []

    def test_generate_writes_the_coordinator_into_a_new_directory(
        self, writer: VSCodeAgentWriter, tmp_path: Path
    ) -> None:
        output = tmp_path / ".github" / "agents" / "nest.agent.md"

        writer.generate(output)

        assert output.read_text(encoding="utf-8") == writer.render()

    def test_generate_all_writes_every_agent_and_survives_a_rerun(
        self, writer: VSCodeAgentWriter, tmp_path: Path
    ) -> None:
        output_dir = tmp_path / ".github" / "agents"
        rendered = writer.render_all()

        writer.generate_all(output_dir)
        (output_dir / "nest.agent.md").write_text("stale", encoding="utf-8")
        writer.generate_all(output_dir)

        assert sorted(path.name for path in output_dir.iterdir()) == sorted(AGENT_FILES)
        for filename, content in rendered.items():
            assert (output_dir / filename).read_text(encoding="utf-8") == content
