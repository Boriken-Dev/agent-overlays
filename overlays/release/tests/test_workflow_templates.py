"""The CI workflow templates of the language overlays, read as text (no YAML parser is a test dependency)."""
from __future__ import annotations

import re
from pathlib import Path

OVERLAYS = Path(__file__).resolve().parents[2]
RUST = OVERLAYS / "rust" / "references" / "workflows" / "rust"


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
