"""A read-only check of closed records and unfinished work across repositories.

Each problem has a kind:

- ``off-main``: a record closed since the day names a commit that is not on origin's default branch, under neither
  its id nor its subject (a rebased batch keeps the subject).
- ``no-evidence``: a closed record names no commit and carries no owner quote or moved-to.
- ``missing-target``: a record closed as moved to another one that does not exist.
- ``unticked``: a completed plan with open progress boxes and no owner quote.
- ``no-remote``: not a git repository, or one without a remote.
- ``stale``: uncommitted files last written more than 24 hours ago.
- ``warning``: a design decision marked adopted or decided with no word of the owner. A heuristic: a section of a
  ``decisions.md`` (or a file under ``.agents/decisions/decided/``) whose status says adopted, decided or accepted
  and which never mentions an owner.

A repository with no ``findings/`` or ``plans/`` folder is reported as ``no-records``: nothing about its records was
checked. A family of repositories that keeps its records in one place names it with `stores`, or in each
repository's ``.agents/records.toml`` (``[audit] store = "../owner-repo"``, relative to the repository). The records
of a shared store are checked once, a commit counting when any of the repositories audited with it (or the one that
holds the store) has it.

Standard library only; Python 3.9 or later.
"""

from __future__ import annotations

import datetime
import re
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional

import _closing
from _records import parse_frontmatter, tomllib

STALE_SECONDS = 24 * 60 * 60

# Text ids need a digit and a letter, so that plain numbers and words are not taken for commits.
_HEX_RE = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
_MOVED_RE = re.compile(r"\bmoved to\s+(`[^`\n]+`|\S+)", re.IGNORECASE)
_DECIDED_RE = re.compile(r"(?im)^\W*(?:status\W+)?(?:adopted|decided|accepted)\b|\bstatus\b.*\b(?:adopted|decided|accepted)\b"
                         r"|^#+ .*\((?:adopted|decided|accepted)\b")
_OWNER_RE = re.compile(r"(?i)\bowner(?:'s)?\b|\bowner_quote\b")
_DAY_RE = re.compile(r"\d{4}-\d\d-\d\d")


class Problem(NamedTuple):
    repo: str
    kind: str
    where: str
    detail: str

    def line(self) -> str:
        if self.kind == "no-records":
            return "NO RECORDS at %s: nothing was checked" % self.where
        return "%s: %s: %s: %s" % (self.repo, self.kind, self.where, self.detail)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _section(body: str, heading: str) -> str:
    return "\n".join(m.group(0) for m in re.finditer(r"(?ms)^## %s.*?(?=^## |\Z)" % heading, body))


def _closed_records(store: Path) -> "list[tuple[str, Path]]":
    out: "list[tuple[str, Path]]" = []
    for kind, folder in (("plans", "completed"), ("findings", "processed")):
        base = store / kind / folder
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if entry.is_dir() and (entry / "README.md").is_file():
                out.append((kind, entry / "README.md"))
            elif entry.suffix.lower() == ".md" and entry.name.lower() not in ("readme.md", "index.md"):
                out.append((kind, entry))
    return out


def _closed_day(meta: "dict[str, Any]", body: str, path: Path) -> datetime.date:
    days = [str(meta.get(k, "")) for k in ("closed", "processed", "completed", "updated")]
    days += re.findall(r"(?m)^## Resolution \((\d{4}-\d\d-\d\d)\)", body)
    found = []
    for text in days:
        match = _DAY_RE.search(text)
        if match:
            try:
                found.append(datetime.date.fromisoformat(match.group(0)))
            except ValueError:
                pass
    return max(found) if found else datetime.date.fromtimestamp(path.stat().st_mtime)


class _Main:
    """What is on a repository's default branch, read once."""

    def __init__(self, repo: Path):
        self.repo = repo
        self.ref = _closing.default_ref(repo, online=False)
        self.ids: "set[str]" = set()
        self.subjects: "set[str]" = set()
        if self.ref:
            for line in _closing.git(repo, "log", "--format=%H %s", self.ref).stdout.splitlines():
                sha, _, subject = line.partition(" ")
                self.ids.add(sha)
                self.subjects.add(subject)

    def commit(self, given: str) -> str:
        return _closing.git(self.repo, "rev-parse", "-q", "--verify", given + "^{commit}").stdout.strip()

    def holds(self, sha: str) -> bool:
        if sha in self.ids:
            return True
        return _closing.git(self.repo, "show", "-s", "--format=%s", sha).stdout.rstrip("\n") in self.subjects


def _moved_tokens(text: str) -> "list[str]":
    """What follows "moved to", when it reads as a record: a `.md` path or `repo:name`."""
    out = []
    for raw in _MOVED_RE.findall(text):
        token = raw.strip("`").rstrip(".,;:)]\"'")
        if "://" in token:
            continue
        if token.endswith(".md") or re.match(r"^[\w.-]{2,}:[\w./-]*[\w/-]$", token):
            out.append(token)
    return out


def _check_records(name: str, store: Path, since: datetime.date, mains: "list[_Main]") -> "list[Problem]":
    problems: "list[Problem]" = []
    others: "dict[str, _Main]" = {}
    for kind, path in _closed_records(store):
        text = _read(path)
        meta, body, _ = parse_frontmatter(text, typed=True)
        if _closed_day(meta, body, path) < since:
            continue
        where = path.relative_to(store).as_posix()
        here = mains
        other = str(meta.get("commit_repo") or "")
        if other:
            if other not in others:
                others[other] = _Main(Path(other))
            here = [others[other]]
        here = [m for m in here if m.ref]
        listed = meta.get("commits") or []
        listed = [str(c) for c in (listed if isinstance(listed, list) else [listed])]
        said = str(meta.get("outcome") or "") + "\n" + _section(body, "Resolution")
        if kind == "plans":
            said += "\n" + _section(body, "Progress")

        named = 0
        if here:
            refs = ", ".join("%s of %s" % (m.ref, m.repo.name) for m in here)
            seen: "set[str]" = set()
            for given, explicit in [(c, True) for c in listed] + [(c, False) for c in _HEX_RE.findall(said)]:
                found = [(m, m.commit(given)) for m in here]
                found = [(m, sha) for m, sha in found if sha]
                if not found:
                    if explicit:
                        problems.append(Problem(name, "off-main", where, "commit %s is not in %s" % (
                            given, ", ".join(m.repo.name for m in here))))
                    continue
                named += 1
                sha = found[0][1]
                if sha not in seen:
                    seen.add(sha)
                    if not any(m.holds(s) for m, s in found):
                        problems.append(Problem(name, "off-main", where,
                                                "commit %s is not on %s" % (given[:10], refs)))
        else:
            named = len(listed) + len(_HEX_RE.findall(said))

        moved = [str(meta["moved_to"])] if meta.get("moved_to") else _moved_tokens(said)
        missing = [t for t in moved if _closing.find_target(t, store / kind) is None]
        for target in missing:
            problems.append(Problem(name, "missing-target", where, "moved to %s, which does not exist" % target))

        owner = bool(meta.get("owner_quote"))
        if not named and not owner and not moved:
            problems.append(Problem(name, "no-evidence", where, "closed with no commit, owner quote or moved-to"))
        if kind == "plans" and not owner:
            open_boxes = len(re.findall(r"(?m)^- \[[ /!]\] ", _section(body, "Progress")))
            if open_boxes:
                problems.append(Problem(name, "unticked", where, "done with %d open box(es)" % open_boxes))
    return problems


def _check_worktree(name: str, repo: Path, now: float) -> "list[Problem]":
    entries = _closing.git(repo, "status", "--porcelain", "-z", "--untracked-files=all").stdout.split("\0")
    stale = []
    skip = False
    for entry in entries:
        if skip or len(entry) < 4:
            skip = False
            continue
        state, rel = entry[:2], entry[3:]
        skip = "R" in state or "C" in state  # the next field is the old name
        path = repo / rel
        try:
            if now - path.stat().st_mtime > STALE_SECONDS:
                stale.append(rel)
        except OSError:
            continue
    if not stale:
        return []
    more = " and %d more" % (len(stale) - 5) if len(stale) > 5 else ""
    return [Problem(name, "stale", "worktree", "uncommitted for over 24 h: %s%s" % (", ".join(stale[:5]), more))]


def _check_decisions(name: str, repo: Path, store: Path, since: datetime.date) -> "list[Problem]":
    problems: "list[Problem]" = []
    files = [repo / rel for rel in _closing.git(repo, "ls-files", "-z").stdout.split("\0")
             if rel.rsplit("/", 1)[-1].lower() == "decisions.md"]
    files.append(store / "decisions.md")
    for path in dict.fromkeys(files):
        if not path.is_file() or datetime.date.fromtimestamp(path.stat().st_mtime) < since:
            continue
        for part in re.split(r"(?m)^(?=#+ )", _read(path)):
            if _DECIDED_RE.search(part) and not _OWNER_RE.search(part):
                title = part.splitlines()[0].lstrip("# ") if part.strip() else path.name
                try:
                    where = path.relative_to(repo).as_posix()
                except ValueError:
                    where = str(path)
                problems.append(Problem(name, "warning", where, "%r is marked decided with no owner's word" % title[:80]))
    decided = store / "decisions" / "decided"
    if decided.is_dir():
        for path in sorted(decided.rglob("*.md")):
            meta, body, _ = parse_frontmatter(_read(path), typed=True)
            if _closed_day(dict(meta, closed=meta.get("decided") or meta.get("created")), "", path) < since:
                continue
            if not meta.get("owner_quote") and not _OWNER_RE.search(body):
                problems.append(Problem(name, "warning", path.relative_to(store).as_posix(),
                                        "decided with no owner's word"))
    return problems


def _store_dir(given: Path) -> Path:
    """The folder that holds `findings/` and `plans/`: a project's `.agents/`, or a store given itself."""
    if (given / ".agents").is_dir():
        return given / ".agents"
    if any((given / kind).is_dir() for kind in ("findings", "plans", "decisions")) or given.name == ".agents":
        return given
    return given / ".agents"


def _configured_store(repo: Path) -> Optional[Path]:
    config = repo / ".agents" / "records.toml"
    if tomllib is None or not config.is_file():
        return None
    try:
        value = tomllib.loads(_read(config)).get("audit", {}).get("store")
    except (ValueError, AttributeError):
        return None
    return (repo / Path(str(value)).expanduser()).resolve() if value else None


def audit(repos: "list[Path]", since: datetime.date, *, fetch: bool = False, now: Optional[float] = None,
          stores: "Optional[dict[Path, Path]]" = None) -> "list[Problem]":
    """Every problem in `repos` (project directories) for records closed on or after `since`. `stores` maps a
    repository to the project or store directory that holds its records."""
    now = time.time() if now is None else now
    stores = {Path(k).expanduser().resolve(): Path(v).expanduser().resolve() for k, v in (stores or {}).items()}
    problems: "list[Problem]" = []
    #: store folder -> (the name it is reported under, the repositories whose commits count for it)
    shared: "dict[Path, tuple[str, list[_Main]]]" = {}
    for given in repos:
        repo = Path(given).expanduser().resolve()
        name = repo.name
        if not repo.is_dir():
            problems.append(Problem(name, "no-remote", str(repo), "no such directory"))
            continue
        main: Optional[_Main] = None
        if not _closing.is_repo(repo):
            problems.append(Problem(name, "no-remote", ".", "not a git repository"))
        else:
            if not _closing.git(repo, "remote").stdout.strip():
                problems.append(Problem(name, "no-remote", ".", "the repository has no remote"))
            else:
                if fetch and _closing.git(repo, "fetch", "--quiet", "--prune", "origin").returncode:
                    problems.append(Problem(name, "no-remote", ".", "git fetch origin failed; refs may be old"))
                main = _Main(repo)
                if not main.ref:
                    problems.append(Problem(name, "no-remote", ".", "origin's default branch is unknown"))
            problems += _check_worktree(name, repo, now)

        target = stores.get(repo) or _configured_store(repo)
        store = _store_dir(target or repo).resolve()
        if not any((store / kind).is_dir() for kind in ("findings", "plans")):
            problems.append(Problem(name, "no-records", str(repo), ""))
        if store not in shared:
            owner = store.parent if store.name == ".agents" else store
            mains = []
            if target and owner != repo and _closing.is_repo(owner):
                mains.append(_Main(owner))
            shared[store] = (name if not target else owner.name, mains)
        if main is not None:
            shared[store][1].append(main)
        problems += _check_decisions(name, repo, repo / ".agents", since)

    for store, (name, mains) in shared.items():
        problems += _check_records(name, store, since, mains)
    return problems
