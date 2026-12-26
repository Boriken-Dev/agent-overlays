"""Tests for the `pyshared` skill and the shared `floor_constraints.py`."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

import pyshared

OVERLAY = Path(__file__).resolve().parents[1]
HASH = "0123456789abcdef0123456789abcdef01234567"


def _run(*args):
    return subprocess.run(
        [sys.executable, "-I", str(OVERLAY / "skills" / "pyshared" / "pyshared.py"), *args],
        capture_output=True, text=True,
    )


def test_every_shared_file_has_a_source_header_and_lf():
    names = pyshared.shared_files()
    assert "tests/hermetic.py" in names and "tools/floor_constraints.py" in names
    for rel in names:
        data = (pyshared.SHARED / rel).read_bytes()
        found = pyshared._provenance(data)
        assert found is not None, rel
        assert found[1].group("commit") == b"SOURCE" and found[1].group("path").decode() == rel
        assert b"\r" not in data


def test_check_passes_after_update_with_a_commit_and_fails_on_edit(tmp_path):
    for rel in pyshared.shared_files():
        pyshared.write(tmp_path, rel, HASH)
    copy = tmp_path / "tests" / "hermetic.py"
    assert HASH.encode() in copy.read_bytes() and b"commit SOURCE" not in copy.read_bytes()
    assert pyshared.compare(tmp_path, pyshared.shared_files()) == []
    assert _run("check", str(tmp_path)).returncode == 0

    copy.write_bytes(copy.read_bytes() + b"# local edit\n")
    done = _run("check", str(tmp_path))
    assert done.returncode == 1 and "tests/hermetic.py: differs" in done.stdout


def test_check_names_a_copy_without_header_and_skips_files_not_held(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "floor_constraints.py").write_bytes(b"print(1)\n")
    assert pyshared.compare(tmp_path, pyshared.shared_files()) == [
        ("tools/floor_constraints.py", "no provenance header for this file")
    ]


def test_update_default_rewrites_only_held_files_and_all_adds_the_rest(tmp_path):
    held = tmp_path / "tests" / "hermetic.py"
    held.parent.mkdir()
    held.write_bytes(b"old\n")
    assert _run("update", str(tmp_path), "--commit", HASH).returncode == 0
    assert [p.name for p in tmp_path.rglob("*.py")] == ["hermetic.py"]
    assert b"\r" not in held.read_bytes()

    assert _run("update", str(tmp_path), "--all", "--commit", HASH).returncode == 0
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.py")) == (
        pyshared.shared_files()
    )
    assert _run("check", str(tmp_path)).returncode == 0


def test_update_refuses_unknown_names_and_paths_outside_the_repo(tmp_path):
    assert _run("update", str(tmp_path), "tests/nope.py", "--commit", HASH).returncode != 0
    with pytest.raises(SystemExit):
        pyshared.write(tmp_path, "../escape.py", HASH)
    assert not (tmp_path.parent / "escape.py").exists()


def test_list_prints_the_shared_files():
    done = _run("list")
    assert done.stdout.split() == pyshared.shared_files()


# --- floor_constraints.py ---------------------------------------------------

def _floors():
    path = OVERLAY / "repo" / "tools" / "floor_constraints.py"
    spec = importlib.util.spec_from_file_location("floor_constraints", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pins_take_the_lower_bound_of_every_requirement_that_has_one():
    floors = _floors()
    specs = [
        "requests>=2.31,<3",
        "rich[jupyter] >= 13.0 ; python_version >= '3.9'",
        "tomli~=2.0",
        "exact==1.2.3",
        "unbounded",
        "upper<2",
        "requests>=2.31,<3",
    ]
    assert floors.pins(specs) == [
        "requests==2.31", "rich==13.0 ; python_version >= '3.9'", "tomli==2.0", "exact==1.2.3",
    ]


def test_floor_constraints_skips_dev_and_docs_extras(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "x"\ndependencies = ["a>=1.0"]\n'
        "[project.optional-dependencies]\n"
        'dev = ["pytest>=8"]\ndocs = ["mkdocs>=1"]\nyaml = ["pyyaml>=6.0"]\n',
    )
    out = tmp_path / "floors.txt"
    floors = _floors()
    assert floors.main(["--pyproject", str(pyproject), "--output", str(out)]) == 0
    assert out.read_bytes() == b"a==1.0\npyyaml==6.0\n"
    assert floors.main(
        ["--pyproject", str(pyproject), "--output", str(out), "--skip-extra", "yaml"]
    ) == 0
    assert out.read_bytes() == b"a==1.0\npytest==8\nmkdocs==1\n"
    assert floors.main(["--pyproject", str(tmp_path / "missing.toml")]) == 2


def test_the_shared_files_are_black_clean_at_the_floor():
    """A repository may not edit its copy, so a copy must pass its `black --check` as shipped."""
    pytest.importorskip("black")
    done = subprocess.run(
        [sys.executable, "-m", "black", "--check", "--target-version", "py39", str(OVERLAY / "repo")],
        capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
