"""Tests for nest init CLI command."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from nest.cli.main import app
from nest.core.exceptions import ModelError, NestError

runner = CliRunner()


@patch("nest.cli.init_cmd.create_init_service")
def test_init_initializes_the_dir_target_and_shows_next_steps(
    mock_create_service: MagicMock, tmp_path: Path
) -> None:
    """The service runs on the --dir target; the output guides the next steps."""
    mock_service = MagicMock()
    mock_create_service.return_value = mock_service

    result = runner.invoke(app, ["init", "--dir", str(tmp_path)])

    assert result.exit_code == 0
    assert mock_service.execute.call_args.args[0] == tmp_path
    assert "Nest project initialized!" in result.output
    assert "Drop your documents into _nest_sources/" in result.output
    assert "nest sync" in result.output
    assert "select 'Nest' from the agent dropdown" in result.output
    assert "Supported formats: PDF, DOCX, PPTX, XLSX, HTML" in result.output


def test_init_rejects_positional_argument() -> None:
    """Verify that passing a positional argument exits with code 2 (AC2)."""
    result = runner.invoke(app, ["init", "some-name"])

    # Typer/Click should reject the unexpected argument with exit code 2
    assert result.exit_code == 2
    assert "unexpected" in result.output.lower() or "got unexpected" in result.output.lower()


@patch("nest.cli.init_cmd.create_init_service")
def test_init_error_already_exists(mock_create_service: MagicMock, tmp_path: Path) -> None:
    """Verify error message format for existing project."""
    # Mock service to raise NestError
    mock_service = MagicMock()
    mock_service.execute.side_effect = NestError("Nest project already exists")
    mock_create_service.return_value = mock_service

    result = runner.invoke(app, ["init", "--dir", str(tmp_path)])

    # Should show error in What → Why → Action format
    assert result.exit_code == 1
    assert "already exists" in result.output.lower()
    assert "reason:" in result.output.lower()
    assert "action:" in result.output.lower()
    assert "nest sync" in result.output.lower()  # Should suggest using sync instead


@patch("nest.cli.init_cmd.create_init_service")
def test_init_error_model_download_failure(mock_create_service: MagicMock, tmp_path: Path) -> None:
    """Verify error message format for model download failures."""
    # Mock service to raise ModelError
    mock_service = MagicMock()
    mock_service.execute.side_effect = ModelError("Network timeout after 3 retries")
    mock_create_service.return_value = mock_service

    result = runner.invoke(app, ["init", "--dir", str(tmp_path)])

    # Should show error in What → Why → Action format
    assert result.exit_code == 1
    assert "cannot download ml models" in result.output.lower()
    assert "reason:" in result.output.lower()
    assert "action:" in result.output.lower()
    assert "internet connection" in result.output.lower()
