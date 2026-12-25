"""The shared mutation runner against a throwaway package: one mutant a test
kills and one that survives."""
import subprocess
import sys
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parents[1] / "repo" / "tests" / "mutation"

MUTANTS = '''\
from __future__ import annotations
from typing import NamedTuple
{package}

class Mutant(NamedTuple):
    id: str
    file: str
    old: str
    new: str
    tests: tuple
    note: str
    platform: object = None

MUTANTS = [
    Mutant("killed", "core.py", "return a + b", "return a - b",
           ("tests/test_tiny.py",), "sum"),
    Mutant("survives", "core.py", "return 1  # unchecked", "return 2  # unchecked",
           ("tests/test_tiny.py",), "unchecked"),
]
'''


def make_repo(root: Path, name: str = "tiny", declare: bool = False, extra: str = ""):
    package = root / "src" / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes("from .core import add, unchecked\n".encode())
    (package / "core.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef unchecked():\n    return 1  # unchecked\n",
    )
    if extra:
        (root / "src" / extra).mkdir()
        (root / "src" / extra / "__init__.py").write_bytes("".encode())
    (root / "tests").mkdir()
    (root / "tests" / "test_tiny.py").write_text(
        f"import {name}\n\n\ndef test_add():\n    assert {name}.add(2, 3) == 5\n"
    )
    mutation = root / "tests" / "mutation"
    mutation.mkdir()
    for file in ("run.py", "mutation_check.py"):
        (mutation / file).write_bytes((SHARED / file).read_bytes())
    line = f'PACKAGE = "{name}"\n' if declare else ""
    (mutation / "mutants.py").write_bytes(MUTANTS.format(package=line).encode())
    return mutation / "run.py"


def run(script: Path, *args: str):
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=script.parents[2], capture_output=True, text=True, timeout=300,
    )


@pytest.mark.parametrize("declare", [False, True])
def test_kills_one_mutant_and_reports_the_survivor(tmp_path, declare):
    script = make_repo(tmp_path, declare=declare)
    done = run(script)
    assert "control: 1 named tests pass" in done.stdout, done.stdout + done.stderr
    assert "killed" in done.stdout and "KILLED" in done.stdout
    assert "survives" in done.stdout and "SURVIVED" in done.stdout
    assert "1 killed, 1 survived" in done.stdout
    assert done.returncode == 1
    assert (tmp_path / "src" / "tiny" / "core.py").read_text().count("a + b") == 1


def test_only_the_killed_mutant_gives_exit_zero(tmp_path):
    script = make_repo(tmp_path)
    done = run(script, "killed")
    assert done.returncode == 0, done.stdout + done.stderr


def test_declared_package_wins_over_several_directories(tmp_path):
    script = make_repo(tmp_path, declare=True, extra="other")
    assert run(script, "killed").returncode == 0


def test_several_packages_without_a_declaration_fail_clearly(tmp_path):
    script = make_repo(tmp_path, extra="other")
    done = run(script, "--list")
    assert done.returncode != 0
    assert 'set PACKAGE = "<import name>"' in done.stderr


def test_no_package_fails_clearly(tmp_path):
    script = make_repo(tmp_path)
    (tmp_path / "src" / "tiny" / "__init__.py").unlink()
    done = run(script, "--list")
    assert done.returncode != 0 and "cannot tell which package" in done.stderr
