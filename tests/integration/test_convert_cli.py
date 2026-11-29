"""The real `nest convert` command in-process on real directories, without Docling work.

Only text and unsupported files are used, so no model is loaded. Native conversion
of real documents is covered by tests/e2e/test_convert_e2e.py.
"""

from pathlib import Path

from typer.testing import CliRunner

from nest.adapters.manifest import ManifestAdapter
from nest.cli.main import app

runner = CliRunner()


def test_missing_path_fails_with_reason(tmp_path: Path) -> None:
    result = runner.invoke(app, ["convert", str(tmp_path / "missing.pdf")])

    assert result.exit_code == 1, result.output
    assert "Convert failed" in result.output
    assert "Path not found" in result.output


def test_unsupported_single_file_fails_naming_the_type(tmp_path: Path) -> None:
    archive = tmp_path / "archive.zip"
    archive.write_bytes(b"PK\x03\x04" + b"\x00" * 32)

    result = runner.invoke(app, ["convert", str(archive)])

    assert result.exit_code == 1, result.output
    assert "Convert failed" in result.output
    assert "Unsupported file type" in result.output
    assert ".zip" in result.output


def test_directory_without_output_leaves_text_in_place_and_ignores_hidden_subtree(
    tmp_path: Path,
) -> None:
    docs = tmp_path / "docs"
    (docs / "reports").mkdir(parents=True)
    (docs / ".hidden").mkdir()
    (docs / "notes.txt").write_bytes(b"original notes\n")
    (docs / ".hidden" / "secret.txt").write_bytes(b"secret\n")
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))

    result = runner.invoke(app, ["convert", str(docs)])

    assert result.exit_code == 0, result.output
    assert "left in place" in result.output
    assert (docs / "notes.txt").read_bytes() == b"original notes\n"
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")) == before


def test_output_directory_receives_a_mirrored_copy_of_text_files(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    (docs / "reports").mkdir(parents=True)
    (docs / ".hidden").mkdir()
    (docs / "notes.txt").write_bytes(b"original notes\n")
    (docs / "reports" / "plan.yaml").write_bytes(b"plan: 1\n")
    (docs / ".hidden" / "secret.txt").write_bytes(b"secret\n")
    out = tmp_path / "out"

    result = runner.invoke(app, ["convert", str(docs), "--output", str(out)])

    assert result.exit_code == 0, result.output
    assert (out / "notes.txt").read_bytes() == b"original notes\n"
    assert (out / "reports" / "plan.yaml").read_bytes() == b"plan: 1\n"
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "notes.txt",
        "reports/plan.yaml",
    ]
    assert (docs / "notes.txt").read_bytes() == b"original notes\n"


def test_explicitly_named_hidden_file_is_converted(
    tmp_path: Path,
) -> None:
    hidden = tmp_path / ".private.txt"
    hidden.write_bytes(b"explicit\n")
    out = tmp_path / "out"

    result = runner.invoke(app, ["convert", str(hidden), "--output", str(out)])

    assert result.exit_code == 0, result.output
    assert (out / ".private.txt").read_bytes() == b"explicit\n"


def test_conversion_inside_a_project_leaves_manifest_and_context_untouched(
    tmp_path: Path,
) -> None:
    ManifestAdapter().create(tmp_path)
    (tmp_path / "_nest_context").mkdir()
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "todo.txt").write_bytes(b"todo\n")
    manifest = tmp_path / ".nest" / "manifest.json"
    manifest_before = manifest.read_bytes()

    result = runner.invoke(
        app, ["convert", str(tmp_path / "notes"), "--output", str(tmp_path / "out")]
    )

    assert result.exit_code == 0, result.output
    assert (tmp_path / "out" / "todo.txt").read_bytes() == b"todo\n"
    assert manifest.read_bytes() == manifest_before
    assert list((tmp_path / "_nest_context").iterdir()) == []


def test_existing_output_is_kept_until_force_replaces_it(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    out = tmp_path / "out"
    (docs / "notes.txt").write_bytes(b"first\n")
    first = runner.invoke(app, ["convert", str(docs), "--output", str(out)])
    (docs / "notes.txt").write_bytes(b"second\n")

    kept = runner.invoke(app, ["convert", str(docs), "--output", str(out)])
    kept_bytes = (out / "notes.txt").read_bytes()
    forced = runner.invoke(app, ["convert", str(docs), "--output", str(out), "--force"])

    assert first.exit_code == kept.exit_code == forced.exit_code == 0
    assert "Outputs already present: 1" in kept.output
    assert kept_bytes == b"first\n"
    assert (out / "notes.txt").read_bytes() == b"second\n"
