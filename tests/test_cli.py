"""Smoke tests for the ``finex`` command line."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from finance_explorer.cli import main

ROOT = Path(__file__).resolve().parents[1]
SUBCOMMANDS = ["import", "rebuild", "report", "check"]


def run(*cmd: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT, check=False)


def test_help() -> None:
    res = run(sys.executable, "-m", "finance_explorer", "--help")
    assert res.returncode == 0, res.stderr
    assert "usage: finex" in res.stdout
    for name in SUBCOMMANDS:
        assert name in res.stdout


def test_finex_executable_help() -> None:
    # look next to the running interpreter first (e.g. .venv/Scripts), then on PATH
    exe = shutil.which("finex", path=str(Path(sys.executable).parent)) or shutil.which("finex")
    if exe is None:
        pytest.skip("finex is not installed (pip install -e .[dev])")
    res = run(exe, "--help")
    assert res.returncode == 0, res.stderr
    assert "usage: finex" in res.stdout


@pytest.mark.parametrize("argv", [["import", "some.csv"], ["rebuild"], ["report"], ["check"]])
def test_subcommands_not_implemented(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 1
    assert f"finex {argv[0]}: not implemented yet" in capsys.readouterr().out


def test_no_subcommand_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2
