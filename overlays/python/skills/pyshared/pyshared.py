"""`pyshared` -- keep a repository's copies of the overlay's shared files equal to the overlay's.

    pyshared list                          the shared files, as paths in a repository
    pyshared check REPO                    fail naming each held file that differs or lacks its header
    pyshared update REPO [FILE ...]        write the shared files (--all: every one) into REPO

The shared files are the tree under the overlay's ``repo/``: each is copied verbatim to the same
path in a repository. Its provenance line is

    # From Boriken-Dev/agent-overlays, overlays/python/repo/<path>, at commit <COMMIT>.

in the first lines of the file; in the overlay ``<COMMIT>`` is the word ``SOURCE``, since a commit
cannot hold its own hash. ``check`` treats ``SOURCE`` and a commit hash as equal, then compares bytes.
A shared file is edited in the overlay, never in a copy.

``update`` with no FILE rewrites the files REPO already holds; with FILE names (paths as ``list``
prints them) or ``--all`` it also adds files. Everything is written as LF bytes, and nothing outside
REPO is ever written.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from duho import Cli, Cmd, LoggingArgs

OVERLAY = Path(__file__).resolve().parents[2]
SHARED = OVERLAY / "repo"
PROVENANCE = re.compile(
    rb"^# From Boriken-Dev/agent-overlays, overlays/python/repo/(?P<path>\S+), at commit "
    rb"(?P<commit>SOURCE|[0-9a-f]{7,40})\.\r?$"
)
HEADER_LINES = 6


def shared_files(shared: Path = SHARED) -> "list[str]":
    """Paths of the shared files, relative to a repository root, with ``/``."""
    return sorted(
        path.relative_to(shared).as_posix()
        for path in shared.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    )


def _provenance(data: bytes) -> "tuple[int, re.Match] | None":
    for number, line in enumerate(data.split(b"\n")[:HEADER_LINES]):
        match = PROVENANCE.match(line)
        if match:
            return number, match
    return None


def _stamp(data: bytes, commit: str) -> bytes:
    """``data`` with the commit of its provenance line replaced."""
    found = _provenance(data)
    if found is None:
        return data
    _, match = found
    start = data.find(match.group(0))
    where = start + match.start("commit") - match.start(0)
    return data[:where] + commit.encode() + data[where + len(match.group("commit")):]


def compare(repo: Path, rels: "list[str]", shared: Path = SHARED) -> "list[tuple[str, str]]":
    """``(path, problem)`` for each held file in ``rels`` that differs or has no header."""
    problems = []
    for rel in rels:
        copy = repo / rel
        if not copy.is_file():
            continue
        data = copy.read_bytes()
        found = _provenance(data)
        if found is None or found[1].group("path").decode() != rel:
            problems.append((rel, "no provenance header for this file"))
        elif _stamp(data, "SOURCE") != (shared / rel).read_bytes():
            problems.append((rel, "differs from the overlay"))
    return problems


def write(repo: Path, rel: str, commit: str, shared: Path = SHARED) -> Path:
    """Write the shared file ``rel`` into ``repo`` stamped with ``commit``."""
    target = (repo / rel).resolve()
    root = repo.resolve()
    if root != target and root not in target.parents:
        raise SystemExit(f"error: refusing to write outside {root}: {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_stamp((shared / rel).read_bytes(), commit))
    return target


def _commit() -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(OVERLAY), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        done = None
    out = done.stdout.strip() if done and done.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}", out):
        raise SystemExit("error: the overlay is not in a git checkout; name the commit with --commit")
    return out


def _repo(value: str) -> Path:
    repo = Path(value).expanduser()
    if not repo.is_dir():
        raise SystemExit(f"error: {value} is not a directory")
    return repo


class Pyshared(LoggingArgs, Cli):
    """Keep a repository's copies of the Python overlay's shared files equal to the overlay's."""

    _parsername_ = "pyshared"

    class List(Cmd):
        """Print the shared files."""

        _parsername_ = "list"

        def __call__(self) -> int:
            for rel in shared_files():
                print(rel)
            return 0

    class Check(Cmd):
        """Exit 1 naming each shared file REPO holds that differs from the overlay's or has no header."""

        _parsername_ = "check"

        repo: str = "."
        "The repository root."
        ("repo",)

        def __call__(self) -> int:
            problems = compare(_repo(self.repo), shared_files())
            for rel, problem in problems:
                print(f"{rel}: {problem}")
            return 1 if problems else 0

    class Update(Cmd):
        """Write shared files into REPO, stamped with the overlay's commit."""

        _parsername_ = "update"

        repo: str = "."
        "The repository root."
        ("repo",)

        files: "list[str]" = []
        "Shared files to write (as `list` prints them); default: the ones REPO already holds."
        ("files",)

        all: bool = False
        "Write every shared file."
        ("--all",)

        commit: str = ""
        "The commit to stamp (default: the overlay checkout's HEAD)."
        ("--commit",)

        def __call__(self) -> int:
            repo = _repo(self.repo)
            known = shared_files()
            unknown = [name for name in self.files if name not in known]
            if unknown:
                raise SystemExit("error: not a shared file: " + ", ".join(unknown))
            if self.all:
                chosen = known
            elif self.files:
                chosen = list(self.files)
            else:
                chosen = [rel for rel in known if (repo / rel).is_file()]
            commit = self.commit or _commit()
            if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
                raise SystemExit(f"error: not a commit hash: {commit}")
            for rel in chosen:
                print(f"wrote {write(repo, rel, commit)}")
            return 0

    _subcommands_ = [List, Check, Update]


if __name__ == "__main__":
    from duho import main as _duho_main

    raise SystemExit(_duho_main(Pyshared))
