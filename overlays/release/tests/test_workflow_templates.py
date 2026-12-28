"""The CI workflow templates of the language overlays, read as text (no YAML parser is a test dependency)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

OVERLAYS = Path(__file__).resolve().parents[2]
RUST = OVERLAYS / "rust" / "references" / "workflows" / "rust"
PYTHON = OVERLAYS / "python" / "references" / "workflows" / "python"

pytestmark = pytest.mark.skipif(not (RUST.is_dir() and PYTHON.is_dir()),
                                reason="the rust and python overlays are not beside this one")

PYPROJECT = """[project]
dependencies = ["a>=1.2,<2", "b~=2.0"]
[project.optional-dependencies]
fast = ["c==3.1", "d>=4.0; python_version >= \\"3.11\\""]
dev = ["pytest>=8"]
"""


def jobs_of(path: Path) -> dict[str, str]:
    """Each job's name and its block of lines."""
    body = path.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    blocks = re.split(r"(?m)^  ([A-Za-z][\w-]*):\n", body)
    return dict(zip(blocks[1::2], blocks[2::2]))


def test_the_rust_release_gates_a_guides_build_and_dispatches_its_deploy() -> None:
    template = RUST / "release.yaml"
    jobs = jobs_of(template)
    gate, deploy = jobs["docs-gate"], jobs["docs-deploy"]
    assert "mdbook build" in gate and "deploy-pages" not in gate
    assert re.search(r"needs: \[[^\]]*docs-gate", jobs["github-release"])
    assert "gh workflow run docs.yaml" in deploy and re.search(r"permissions:\n\s+actions: write", deploy)
    top = template.read_text(encoding="utf-8").split("\njobs:\n", 1)[0]
    assert "write" not in top.split("\npermissions:\n", 1)[1], "the grant is the calling job's alone"
    # Optional: a crate with no book.toml builds and dispatches nothing.
    assert "hashFiles('book.toml')" in gate
    assert all("if: steps.book.outputs.present == 'true'" in step for step in gate.split("\n      - ") if "mdbook" in step)
    assert "needs.docs-gate.outputs.book == 'true'" in deploy
    assert "workflow_dispatch:" in (RUST / "docs.yaml").read_text(encoding="utf-8")


def test_the_python_floors_job_pins_every_kind_of_floor_with_its_marker(tmp_path: Path) -> None:
    job = jobs_of(PYTHON / "test.yml")["floors"]
    step = next(s for s in re.split(r"(?m)^      - ", job) if s.startswith("name: Pin every"))
    script = textwrap.dedent(step.split("run: |\n", 1)[1])
    (tmp_path / "pyproject.toml").write_bytes(PYPROJECT.encode())
    (tmp_path / "tools").mkdir()
    shutil.copy(OVERLAYS / "python" / "repo" / "tools" / "floor_constraints.py", tmp_path / "tools")
    # No network: `python -m pip` does nothing, and tomli is the standard library's reader.
    (tmp_path / "stubs" / "pip").mkdir(parents=True)
    (tmp_path / "stubs" / "pip" / "__init__.py").write_bytes(b"")  # a package, so it outranks the real pip
    (tmp_path / "stubs" / "pip" / "__main__.py").write_bytes(b"")
    (tmp_path / "stubs" / "tomli.py").write_bytes(b"from tomllib import load\n")
    for line in script.splitlines():
        if line.startswith("python "):
            subprocess.run([sys.executable, *line.split()[1:]], cwd=tmp_path, check=True,
                           env=dict(os.environ, PYTHONPATH=str(tmp_path / "stubs"), PIP_NO_INDEX="1"))
    assert (tmp_path / "floors.txt").read_text().splitlines() == [
        "a==1.2", "b==2.0", "c==3.1", 'd==4.0 ; python_version >= "3.11"']
    assert "pyshared update REPO tools/floor_constraints.py" in (PYTHON / "test.yml").read_text(encoding="utf-8")
