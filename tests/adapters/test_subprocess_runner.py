"""Tests for SubprocessRunnerAdapter running real Python child processes."""

from __future__ import annotations

import subprocess
import sys

import pytest

from nest.adapters.subprocess_runner import SubprocessRunnerAdapter

_SLEEP = [sys.executable, "-c", "import time; time.sleep(30)"]


def test_run_passes_argv_literally_and_captures_output() -> None:
    script = "import sys; print(sys.argv[1:]); print('oops', file=sys.stderr)"
    args = ["two words", "$HOME", "*"]

    result = SubprocessRunnerAdapter().run([sys.executable, "-c", script, *args])

    assert result.returncode == 0
    assert result.stdout.strip() == repr(args)
    assert result.stderr.strip() == "oops"


def test_nonzero_exit_raises_with_status_and_streams() -> None:
    script = "import sys; print('out'); print('bad', file=sys.stderr); sys.exit(7)"

    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        SubprocessRunnerAdapter().run([sys.executable, "-c", script])

    assert exc_info.value.returncode == 7
    assert exc_info.value.stdout.strip() == "out"
    assert exc_info.value.stderr.strip() == "bad"


def test_missing_executable_raises_file_not_found() -> None:
    with pytest.raises(FileNotFoundError):
        SubprocessRunnerAdapter().run(["nest-test-no-such-executable"])


@pytest.mark.parametrize(
    ("adapter", "timeout"),
    [
        (SubprocessRunnerAdapter(), 1),  # per-call override
        (SubprocessRunnerAdapter(default_timeout=1), None),  # constructor default
    ],
)
def test_child_exceeding_the_timeout_is_stopped(
    adapter: SubprocessRunnerAdapter, timeout: int | None
) -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        adapter.run(_SLEEP, timeout=timeout)
