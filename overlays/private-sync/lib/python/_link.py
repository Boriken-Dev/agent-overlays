"""Per-project ``.agents`` linking, and a sync hand-off -- the private-sync overlay's logic.

The private-sync workflow's logic, used by the ``private-sync`` skill
(``../../skills/private-sync/private_sync.py``) and the session hooks
(``../../hooks/run_link.py``). It exists for one workflow -- keeping each
checkout's private agent state (plans, kb, findings, a user-managed
``AGENTS.md``) outside the public project repo, in a single place that can be
carried between machines.

It points ``<project>/.agents`` at a store, and reconciles the copy it made if
symlinking wasn't available. Two things around that are **conventions, not
requirements**:

- **Where stores live.** ``<agents_dir>/projects/<name>`` is only the default; see
  ``store_root`` (``--store-dir`` / ``AGENTS_STORE_DIR``, absolute paths allowed).
- **How a store reaches other machines.** ``hooks/sync`` owns that if present. The
  bundled git path is a convenience, not the model -- a store that never leaves the
  machine is a perfectly valid setup.

- ``link_project`` — symlink (or ``--copy``) ``<project>/.agents`` to its store,
  adopting an existing real ``.agents/`` into the store on the first link.
- ``sync_agents`` — reconcile a copy-mode project, then hand off to ``hooks/sync``
  or the built-in git path.
- ``ensure_store_gitignore`` — the default ignore rules of a store kept in git,
  written once by the built-in git path.

Kept out of the skill (which only wires args to these). **Pure stdlib**
(``os``/``shutil``/``subprocess``) -- no ``duho`` -- so the skill and the hooks
can load it by path with no dependency or PYTHONPATH setup.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional


#: Default subdirectory of the agents dir that holds per-project stores. This is
#: a convention, not a requirement.
#: Override per-invocation with ``--store-dir`` or ``AGENTS_STORE_DIR`` (which
#: may be an absolute path, putting the stores outside the agents dir entirely).
DEFAULT_STORE_SUBDIR = "projects"


def default_agents_dir() -> Path:
    """The user store, read at call time: ``$AGENTS_HOME``, else ``~/.agents``."""
    return Path(os.environ.get("AGENTS_HOME") or Path.home() / ".agents")


def store_root(agents_dir: Path, store_dir: "str | os.PathLike | None" = None) -> Path:
    """Directory holding the per-project stores.

    Resolution order: explicit argument, ``AGENTS_STORE_DIR``, then
    ``<agents_dir>/projects``. An absolute value is used as-is."""
    raw = store_dir or os.environ.get("AGENTS_STORE_DIR") or DEFAULT_STORE_SUBDIR
    p = Path(raw).expanduser()
    return p if p.is_absolute() else agents_dir / p


def project_store(
    agents_dir: Path, name: str, store_dir: "str | os.PathLike | None" = None
) -> Path:
    """Path to a project's private store."""
    return store_root(agents_dir, store_dir) / name


def resolve_name(project_dir: Path, name: Optional[str]) -> str:
    """Store name for a project: an explicit ``--name`` or the dir's basename."""
    return name or Path(project_dir).resolve().name


def _copy_tree(src: Path, dst: Path, *, overwrite: bool, log=None) -> int:
    """Recursively copy files from ``src`` into ``dst``. Returns the file count.
    With ``overwrite=False`` an existing destination file is left untouched.
    A symlink that points nowhere, or at a directory, is skipped with a warning
    through ``log``."""
    count = 0
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_root = dst / rel
        target_root.mkdir(parents=True, exist_ok=True)
        for dname in dirs:
            if os.path.islink(str(Path(root) / dname)) and log:
                log("WARN: skipped the symlinked directory %s", Path(root, dname))
        for fname in files:
            source = Path(root) / fname
            if os.path.islink(str(source)) and not os.path.exists(str(source)):
                if log:
                    log("WARN: skipped the dangling symlink %s", source)
                continue
            target = target_root / fname
            if target.exists() and not overwrite:
                continue
            shutil.copy2(str(source), str(target))
            count += 1
    return count


def _adopt_tree(src: Path, store: Path, log) -> None:
    """Put ``src``'s files into ``store`` (``src`` wins a file both have), all or nothing.

    The store's new content is built in ``.incoming-<pid>`` beside it and swapped in with renames, so a
    failure while copying leaves the store, and ``src``, as they were."""
    incoming = store.parent / (".incoming-%d" % os.getpid())
    old = store.parent / (".replaced-%d" % os.getpid())
    for leftover in (incoming, old):
        shutil.rmtree(str(leftover), ignore_errors=True)
    try:
        incoming.mkdir(parents=True)
        if store.is_dir():
            _copy_tree(store, incoming, overwrite=True)
        _copy_tree(src, incoming, overwrite=True, log=log)
    except (OSError, shutil.Error) as exc:
        shutil.rmtree(str(incoming), ignore_errors=True)
        raise SystemExit("error: copying %s failed (%s); the project's .agents and the "
                         "store are unchanged" % (src, exc))
    if store.exists():
        os.replace(str(store), str(old))
    try:
        os.replace(str(incoming), str(store))
    except OSError:
        if old.exists():
            os.replace(str(old), str(store))
        raise
    shutil.rmtree(str(old), ignore_errors=True)


def _real_files(root: Path) -> "dict[str, Path]":
    found = {}
    for path in root.rglob("*"):
        if path.is_file() and path.name != ".gitkeep" and not (
                os.path.islink(str(path)) and not os.path.exists(str(path))):
            found[path.relative_to(root).as_posix()] = path
    return found


def _compare_copies(project_agents: Path, store: Path) -> str:
    """One sentence on how the project's ``.agents`` relates to the store, for a refusal."""
    import filecmp

    mine, theirs = _real_files(project_agents), _real_files(store)
    only_project = sorted(set(mine) - set(theirs))
    only_store = sorted(set(theirs) - set(mine))
    differ = sorted(r for r in set(mine) & set(theirs)
                    if not filecmp.cmp(str(mine[r]), str(theirs[r]), shallow=False))
    if not differ and not only_project and only_store:
        return ("the project copy is a strict subset of the store (%d file(s), every one in "
                "the store unchanged): --force backs it up and keeps the store, losing nothing"
                % len(mine))
    if not differ and only_project and not only_store:
        return ("the store is a strict subset of the project copy (%d file(s) are only in the "
                "project: an earlier adopt may have stopped part way): --force would back up "
                "the project copy and keep the incomplete store; --prefer-project adopts the "
                "project copy into the store instead" % len(only_project))
    if not differ and not only_project and not only_store:
        return "the two hold the same files: --force is safe"
    return ("they diverge: %d only in the project, %d only in the store, %d differ"
            % (len(only_project), len(only_store), len(differ)))


def _store_has_real_content(store: Path) -> bool:
    """True if the store holds anything beyond the seed skeleton (a `.gitkeep`)."""
    if not store.exists():
        return False
    for p in store.rglob("*"):
        if p.is_file() and p.name != ".gitkeep":
            return True
    return False


def _seed_store(store: Path, dry_run: bool) -> None:
    """Create an empty store skeleton (a `plans/` dir kept by a `.gitkeep`)."""
    if dry_run:
        return
    plans = store / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    keep = plans / ".gitkeep"
    if not keep.exists():
        keep.write_text("", encoding="utf-8")


def _is_link(path) -> bool:
    """True for a symlink, and for a Windows junction (which ``os.path.islink`` does not count)."""
    if os.path.islink(str(path)):
        return True
    try:
        return getattr(os.lstat(str(path)), "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def _make_link(store: Path, target: Path) -> bool:
    """Make ``target`` a symlink to the directory ``store``, or a junction where Windows refuses a
    symlink. False when neither can be made."""
    try:
        os.symlink(str(store), str(target), target_is_directory=True)
        return True
    except OSError:
        if os.name != "nt":
            return False
    import _winapi

    try:
        _winapi.CreateJunction(str(store), str(target))
        return True
    except OSError:
        return False


def _is_link_to(target: Path, store: Path) -> bool:
    """True if ``target`` is a link resolving to ``store``."""
    if not _is_link(target):
        return False
    try:
        return Path(os.path.realpath(str(target))) == store.resolve()
    except OSError:
        return False


def _gitignore_excludes_agents(project_dir: Path) -> bool:
    """True if ``.gitignore`` actually excludes this project's ``.agents``.

    A symlink named ``.agents`` is a file to git, so a directory-only pattern
    (``.agents/``) does NOT ignore it -- only a slashless ``.agents`` / ``/.agents``
    does. A copy-mode real directory is excluded by either form, so we only insist
    on a slashless pattern when the link is actually a symlink."""
    gi = project_dir / ".gitignore"
    if not gi.exists():
        return False
    symlinked = _is_link(project_dir / ".agents")
    for raw in gi.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in (".agents", "/.agents"):
            return True
        if not symlinked and line.rstrip("/") in (".agents", "/.agents"):
            return True
    return False


def _tracked_agents_files(project_dir: Path) -> int:
    """How many files under ``<project>/.agents`` the project's git repo tracks.

    Adoption is destructive to *tracked* content: it copies the directory into
    the store and then removes it, which git records as deleting every one of
    those files. A repo that deliberately tracks its ``.agents/`` must therefore
    never be linked. The guard against linking a directory that is a git checkout does not cover this: a tracked plain
    directory has no ``.git`` of its own. Returns 0 when not a git repo."""
    try:
        res = subprocess.run(
            ["git", "-C", str(project_dir), "ls-files", "--", ".agents"],
            capture_output=True, text=True,
        )
    except OSError:
        return 0
    if res.returncode != 0:
        return 0
    return len([ln for ln in res.stdout.splitlines() if ln.strip()])


def _next_backup(project_dir: Path) -> Path:
    cand = project_dir / ".agents.bak"
    i = 1
    while cand.exists() or os.path.islink(str(cand)):
        cand = project_dir / (".agents.bak%d" % i)
        i += 1
    return cand


class _Log:
    def __init__(self, logger):
        self._logger = logger

    def __call__(self, msg, *args):
        if self._logger is not None:
            self._logger.info(msg, *args)


def _linked_worktree(project_dir: Path) -> "tuple[bool, Path | None]":
    """Whether ``project_dir`` is in a linked git worktree (one ``git worktree add`` made), and the
    same folder of the repository's main checkout, None when it has none (a bare repository)."""
    res = _gitout(project_dir, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir",
                  "--show-prefix")
    lines = res.stdout.splitlines()
    if res.returncode or len(lines) < 2 or Path(lines[0]).resolve() == Path(lines[1]).resolve():
        return False, None
    # The main checkout is always the first entry.
    first = _gitout(project_dir, "worktree", "list", "--porcelain").stdout.replace("\r\n", "\n").split("\n\n")[0]
    fields = first.splitlines()
    if not fields or not fields[0].startswith("worktree ") or "bare" in fields:
        return True, None
    return True, Path(fields[0][len("worktree "):]) / (lines[2] if len(lines) > 2 else "")


def _holds_nothing(folder: Path) -> bool:
    """True when ``folder`` has no file and no link at any depth."""
    return not any(files or any(_is_link(Path(root, name)) for name in dirs)
                   for root, dirs, files in os.walk(str(folder)))


def _link_to_main(project_dir: Path, main: "Path | None", agents_dir: Path, *, dry_run: bool, log) -> None:
    """Link a linked worktree's ``.agents`` to the main checkout's. One that holds something, or is a
    checkout or a link already, is left as it is; so is a worktree whose main checkout has none."""
    target = project_dir / ".agents"
    store = main / ".agents" if main is not None else None
    if store is not None and _is_link_to(target, store):
        log("linked (already): %s/.agents -> %s", project_dir.name, store)
        _warn_gitignore(project_dir, log)
        _report_left_out(store, agents_dir, log)
        return
    if _is_link(target) or target.exists() and not (target.is_dir() and _holds_nothing(target)):
        log("skip: %s is a linked git worktree with an .agents of its own; leaving it as it is", project_dir.name)
        return
    if store is None or not store.is_dir():
        log("skip: %s is a linked git worktree and its main checkout has no .agents to link to; link that "
            "one first, or give this worktree a store of its own with --name", project_dir.name)
        return
    if not dry_run:
        if target.exists():
            for root, _dirs, _files in os.walk(str(target), topdown=False):
                os.rmdir(root)
        if not _make_link(store, target):
            log("WARN: %s/.agents could not be linked to %s", project_dir.name, store)
            return
    log("linked: %s/.agents -> %s (the main checkout's)", project_dir.name, store)
    _warn_gitignore(project_dir, log)
    _report_left_out(store, agents_dir, log)


def _is_main_store(project_dir: Path, store: Path) -> bool:
    """True when ``store`` is the ``.agents`` of the main checkout that ``project_dir`` is a linked
    worktree of."""
    main = _linked_worktree(project_dir)[1]
    return main is not None and Path(os.path.realpath(str(main / ".agents"))) == store


def _unlink_store(project_dir: Path, log) -> "Path | None":
    """Remove the link ``<project>/.agents`` and return the store whose files move to the new one.
    None when they are not this project's to move: the main checkout's, or another checkout's."""
    target = project_dir / ".agents"
    store = Path(os.path.realpath(str(target)))
    keep = (store / ".git").exists() or _is_main_store(project_dir, store)
    os.rmdir(str(target)) if os.name == "nt" else os.unlink(str(target))
    if keep:
        log("removed the link %s/.agents; %s keeps its files", project_dir.name, store)
        return None
    log("replaced symlink %s/.agents (its store's files are carried over)", project_dir.name)
    return store


def link_project(
    project_dir,
    agents_dir,
    *,
    name: Optional[str] = None,
    store_dir: "str | os.PathLike | None" = None,
    copy: bool = False,
    force: bool = False,
    dry_run: bool = False,
    logger=None,
    store_repo: Optional[str] = None,
    store_branch: Optional[str] = None,
    prefer_project: bool = False,
) -> str:
    """Link ``<project>/.agents`` to its store (default ``<agents_dir>/projects/<name>``;
    see ``store_root`` -- the layout is a convention, overridable with ``store_dir``).

    ``store_repo`` / ``store_branch`` put the store on a branch of another
    repository instead (see :func:`link_store_repo`), and are recorded so a later
    link of the same project, on any machine, does the same; with neither given,
    a recorded choice is used.

    Default is a symlink; ``--copy`` (or a symlink failure, e.g. Windows without
    privilege) mirrors the store into the project as a real directory instead.
    An existing real ``.agents/`` is *adopted* into an empty store on first link
    (its content moves into the private repo, then the link replaces it). A
    conflict (both the project's ``.agents`` and the store carry real content)
    needs ``--force`` (which backs the project copy up and keeps the store), or
    ``prefer_project`` (which backs the project copy up and puts its files into the
    store, which keeps the files only it has); the refusal says whether one side
    is a strict subset of the other. An adopt copies into a sibling directory and
    renames it into place, so a failure leaves both sides as they were, and a
    symlink that points nowhere is skipped with a warning.
    A ``.agents`` that is itself a git checkout is never adopted -- it is left
    in place untouched (``--force`` backs it up and links the store instead).

    A linked git worktree of a project gets a link to the main checkout's ``.agents``
    (see :func:`_link_to_main`) and never a store of its own, unless ``name``,
    ``store_repo`` or ``store_branch`` asks for one."""
    log = _Log(logger)
    project_dir = Path(project_dir).expanduser().resolve()
    agents_dir = Path(agents_dir).expanduser().resolve()
    if not project_dir.is_dir():
        raise SystemExit("error: project path is not a directory: %s" % project_dir)

    explicit = store_repo is not None or store_branch is not None
    if name is None and not explicit:
        linked, main = _linked_worktree(project_dir)
        if linked:
            _link_to_main(project_dir, main, agents_dir, dry_run=dry_run, log=log)
            return project_dir.name
    name = resolve_name(project_dir, name)
    if explicit and copy:
        raise SystemExit("error: --copy mirrors a store directory; it cannot take "
                         "--store-repo or --store-branch")
    record = None if explicit or copy else store_record(agents_dir, name)
    if explicit or record is not None:
        repo = store_repo if explicit else record["repo"]
        branch = store_branch if explicit else record["branch"]
        return link_store_repo(project_dir, agents_dir, name, repo or "", branch or "",
                               force=force, dry_run=dry_run, record=explicit, log=log)
    if not copy and branch_layout(agents_dir, name, store_dir):
        return _link_branch(project_dir, agents_dir, name, force=force,
                            dry_run=dry_run, log=log)
    store = project_store(agents_dir, name, store_dir)
    target = project_dir / ".agents"
    target_is_link = _is_link(target)

    # Already correctly linked -> idempotent.
    if target_is_link and _is_link_to(target, store):
        if not store.exists():
            _seed_store(store, dry_run)
        log("linked (already): %s/.agents -> %s", project_dir.name, store)
        _warn_gitignore(project_dir, log)
        _report_left_out(store, agents_dir, log)
        return name

    # A .agents whose files are TRACKED by the project's own repo is public
    # content, not a private store: adopting it would rmtree the directory and
    # git would record every tracked file as deleted. Refuse outright --
    # unlike the conflict cases below there is no --force story, because the
    # correct fix is "don't link this repo", never "back it up and link anyway".
    if not target_is_link and target.is_dir():
        n_tracked = _tracked_agents_files(project_dir)
        if n_tracked:
            raise SystemExit(
                "error: %s/.agents has %d file(s) tracked by this repo; linking "
                "would delete them from it. This repo keeps a real .agents/ "
                "-- do not link it."
                % (project_dir.name, n_tracked)
            )

    # A .agents that is itself a git checkout (`.git` is a dir, or a file for
    # worktrees) is managed by something else -- e.g. a hosted-runner session
    # that lists the agents repo as a source and clones it to <project>/.agents.
    # Adopting it would move the whole checkout (.git, foreign remote, branch
    # state) into the store, nesting a repo inside the private repo; a later
    # sync's `git add` would then record it as a bare gitlink. Leave it alone.
    if not target_is_link and target.is_dir() and (target / ".git").exists():
        if not force:
            log(
                "skip: %s/.agents is itself a git checkout; leaving it in place "
                "(re-run with --force to back it up and link the store)",
                project_dir.name,
            )
            _warn_gitignore(project_dir, log)
            return name
        backup = _next_backup(project_dir)
        log("force: backing up git checkout %s/.agents -> %s",
            project_dir.name, backup.name)
        if not dry_run:
            shutil.move(str(target), str(backup))
        target_is_link = False

    # A real .agents dir: adopt into an empty store, or flag a conflict.
    elif not target_is_link and target.is_dir():
        target_has = any(p.is_file() for p in target.rglob("*"))
        if not _store_has_real_content(store):
            if target_has:
                log("adopt: %s/.agents -> store %s", project_dir.name, store)
                if not dry_run:
                    _seed_store(store, False)
                    _adopt_tree(target, store, log)
                    shutil.rmtree(str(target))
            else:
                if not dry_run:
                    shutil.rmtree(str(target))
        elif target_has:
            if not force and not prefer_project:
                raise SystemExit(
                    "error: both %s/.agents and the store %s carry content (%s); re-run "
                    "with --force to back up the project copy and use the store"
                    % (project_dir.name, store, _compare_copies(target, store))
                )
            backup = _next_backup(project_dir)
            if prefer_project:
                log("prefer-project: adopting %s/.agents into %s, backed up at %s",
                    project_dir.name, store, backup.name)
                if not dry_run:
                    _adopt_tree(target, store, log)
            else:
                log("force: backing up %s/.agents -> %s", project_dir.name, backup.name)
            if not dry_run:
                shutil.move(str(target), str(backup))
        else:  # store has content, target is an empty dir
            if not dry_run:
                shutil.rmtree(str(target))
        target_is_link = False
    elif target_is_link:
        # Symlink pointing somewhere else.
        if not force:
            raise SystemExit(
                "error: %s/.agents is already a symlink elsewhere; re-run with --force"
                % project_dir.name
            )
        log("force: replacing existing symlink %s/.agents", project_dir.name)
        if not dry_run:
            os.unlink(str(target))
        target_is_link = False

    # Ensure the store exists (seed an empty skeleton if brand new).
    if not _store_has_real_content(store):
        _seed_store(store, dry_run)
        log("store: %s", store)

    if copy:
        n = 0 if dry_run else _copy_tree(store, target, overwrite=True, log=log)
        log("copied store -> %s/.agents (%s file(s)) [copy mode]", project_dir.name,
            "?" if dry_run else n)
    else:
        if not dry_run:
            try:
                os.symlink(str(store), str(target), target_is_directory=True)
            except OSError as exc:
                log("symlink failed (%s); falling back to a copy", exc)
                _copy_tree(store, target, overwrite=True)
                log("copied store -> %s/.agents [copy fallback]", project_dir.name)
                _warn_gitignore(project_dir, log)
                _report_left_out(store, agents_dir, log)
                return name
        log("linked: %s/.agents -> %s", project_dir.name, store)

    _warn_gitignore(project_dir, log)
    _report_left_out(store, agents_dir, log)
    return name


# --------------------------------------------------------------------------- #
# Branch layout: each project's store is a branch of the agents repo, named
# after the project, and <project>/.agents is a git worktree on that branch.
# --------------------------------------------------------------------------- #

#: ``AGENTS_STORE_LAYOUT``: ``branch`` forces the branch layout, ``dir`` the
#: ``projects/<name>`` directory layout; unset picks per project (see below).
LAYOUT_ENV = "AGENTS_STORE_LAYOUT"

#: Ignore rules a new project branch starts with: the store defaults plus the
#: machine-local and throwaway names a project's .agents collects.
BRANCH_IGNORE = (
    "# Machine- or user-local overrides never sync.",
    "*.local.*",
    "*.local.md",
    "AGENTS.local.md",
    "local.*",
    "local.env",
    "**/logs/*.txt",
    "# Throwaway and tool directories.",
    "scratch/",
    "tmp/",
    "__pycache__/",
    "*.py[cod]",
    ".venv/",
    "node_modules/",
    "# Hidden files and directories (venvs such as .pyvenv, caches), except these.",
    ".*",
    "!.gitignore",
    "!.gitattributes",
    "!.gitkeep",
    "!.ignore",
)


#: ``AGENTS_STORE_IGNORE``: ``deny-all`` (the default) writes ignore rules that keep only the
#: file types they name; ``allow-all`` writes the earlier rules, which keep everything not listed.
IGNORE_POLICY_ENV = "AGENTS_STORE_IGNORE"
IGNORE_POLICIES = ("deny-all", "allow-all")

#: The file types a store or a project's store keeps under ``deny-all``.
KEPT_NAMES = (
    "*.md", "*.toml", "*.json", "*.yaml", "*.yml", "*.txt", "*.cfg", "*.py", "*.sh", "*.ps1",
    "*.png", "*.svg", "*.jpg",
    "*.rs", "*.dart", "*.ts", "*.js", "*.c", "*.h", "*.go", "*.lock", "*.patch",
    ".gitignore", ".gitattributes", ".gitkeep", ".ignore", ".dotagents-install.json",
)

#: Always left out, after the kept names so they win. ``target/`` and ``node_modules/`` hold
#: generated and downloaded files of the kept source types.
DENIED_NAMES = (
    "scratch/", "tmp/", "__pycache__/", "target/", "node_modules/", ".*/", "*.local.*", "local.env", "**/logs/*.txt",
)


def _kept_rules() -> "tuple[str, ...]":
    return ("*", "!*/") + tuple("!" + name for name in KEPT_NAMES) + DENIED_NAMES


#: A new project branch's rules under ``deny-all``.
BRANCH_IGNORE_DENY_ALL = _kept_rules()


def ignore_policy(log=None) -> str:
    """The ignore policy new rules are written under, from ``AGENTS_STORE_IGNORE``."""
    value = os.environ.get(IGNORE_POLICY_ENV, "").strip().lower() or "deny-all"
    if value not in IGNORE_POLICIES:
        raise SystemExit("error: %s must be one of: %s" % (IGNORE_POLICY_ENV, ", ".join(IGNORE_POLICIES)))
    if value == "allow-all" and log:
        log("gitignore: %s=allow-all -- the new rules keep every file they do not list; the "
            "default keeps only the file types it names", IGNORE_POLICY_ENV)
    return value


def branch_ignore_lines(log=None) -> "list[str]":
    """The ``.gitignore`` lines a new project branch starts with, under the current policy."""
    if ignore_policy(log) == "allow-all":
        return list(BRANCH_IGNORE)
    return list(BRANCH_IGNORE_DENY_ALL)


#: Folders whose left-out files are only counted: throwaway ones and caches.
_THROWAWAY = {"scratch", "tmp", "__pycache__", "target", "node_modules", "venv", ".venv", ".pyvenv", ".cache",
              ".tox", ".nox"}
#: Names that look like a secret; they are counted, never printed.
_SECRET_NAME = re.compile(
    r"secret|passw|credential|private[-_]?key|(^|[^a-z])tokens?([^a-z]|$)|(^|\.)env(\.|$)|^id_(rsa|dsa|ecdsa|ed25519)"
    r"|\.(pem|key|pfx|p12|jks|keystore|kdbx|ppk|gpg)$|^\.?(netrc|npmrc|pypirc|pgpass)$", re.IGNORECASE)
#: How many left-out paths are named.
LEFT_OUT_SHOWN = 10


def _left_out(root: Path, within: str = "") -> "tuple[list[str], int, int]":
    """What the ignore rules of the repository ``root`` leave out (under ``within``): the paths to
    name, how many are throwaway files or caches, and how many have a name like a secret. A folder
    ignored as a whole is one path."""
    # --directory: git does not walk into a folder that is ignored as a whole.
    res = _git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory",
               *(["--", ":(literal)" + within] if within else []), capture=True)
    if res.returncode:
        return [], 0, 0
    entries = [entry for entry in res.stdout.split("\0") if entry]
    # A folder in which every file is ignored one by one is listed beside its files.
    parents = {entry.rstrip("/").rpartition("/")[0] for entry in entries}
    venvs: "dict[str, bool]" = {}

    def throwaway(entry: str) -> bool:
        parts = entry.split("/")[:-1]  # the folders; "a/b/" ends in an empty part
        for depth, part in enumerate(parts, 1):
            folder = "/".join(parts[:depth])
            if folder not in venvs:
                venvs[folder] = os.path.exists(os.path.join(str(root), folder, "pyvenv.cfg"))
            if part in _THROWAWAY or part.startswith(".") and part.endswith("_cache") or venvs[folder]:
                return True
        return False

    named, thrown, secret = [], 0, 0
    for entry in entries:
        if entry.endswith("/") and entry[:-1] in parents:
            continue
        if throwaway(entry):
            thrown += 1
        elif any(_SECRET_NAME.search(part) for part in entry.split("/") if part):
            secret += 1
        else:
            named.append(entry)
    return sorted(named), thrown, secret


def _lacking_types(gitignore: Path) -> "list[str]":
    """The kept names an ignore file that keeps only what it names says nothing about. A line with
    the name in it, even a comment (``# *.jpg``), is the owner's decision."""
    try:
        lines = [line.strip() for line in gitignore.read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        return []
    said = {line.lstrip("#! ") for line in lines}
    return [name for name in KEPT_NAMES if name not in said] if "*" in lines else []


def _report_left_out(store: Path, agents_dir: Path, log) -> None:
    """Say what the ignore rules keep out of ``store``: a checkout of its own, or a folder of the
    git-kept ``agents_dir``."""
    root, within = Path(os.path.realpath(str(store))), ""
    if not (root / ".git").exists():
        home = Path(os.path.realpath(str(agents_dir)))
        if not (home / ".git").exists() or home not in root.parents:
            return
        root, within = home, root.relative_to(home).as_posix()
    named, thrown, secret = _left_out(root, within)
    if named:
        log("note: the ignore rules of %s leave out %d path(s), which are not backed up:", root, len(named))
        for path in named[:LEFT_OUT_SHOWN]:
            log("  %s", path)
        if len(named) > LEFT_OUT_SHOWN:
            log("  ... and %d more", len(named) - LEFT_OUT_SHOWN)
    counts = ["%d in scratch, tmp or a cache" % thrown] * bool(thrown)
    counts += ["%d with a name that looks like a secret" % secret] * bool(secret)
    if counts:
        log("note: left out and not listed: %s", ", ".join(counts))
    lacking = _lacking_types(root / ".gitignore")
    if lacking:
        log("note: %s does not keep these file types: %s. To keep one, add a line such as `!%s` beside the "
            "`!*.md` line, and `target/` and `node_modules/` below it; a comment naming the type (`# %s`) "
            "ends this note", root / ".gitignore", " ".join(lacking), lacking[0], lacking[0])


def branch_layout(agents_dir: Path, name: str, store_dir=None) -> bool:
    """True when this project's store is a branch of the agents repo.

    ``AGENTS_STORE_LAYOUT`` decides when set. Otherwise: a git-kept agents dir
    with no ``projects/<name>`` directory (and no ``--store-dir`` /
    ``AGENTS_STORE_DIR`` override) uses the branch layout; an existing
    ``projects/<name>`` keeps the directory layout it already has."""
    forced = (os.environ.get(LAYOUT_ENV) or "").strip().lower()
    if forced in ("branch", "dir"):
        return forced == "branch"
    if store_dir or os.environ.get("AGENTS_STORE_DIR"):
        return False
    if not (Path(agents_dir) / ".git").exists():
        return False
    return not (store_root(agents_dir) / name).exists()


def _gitout(cwd: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    # git writes paths in UTF-8 whatever the console's code page is.
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          encoding="utf-8", errors="replace", check=False)


def _worktree_branch(target: Path, agents_dir: Path) -> "str | None":
    """The branch ``target`` has checked out, if it is a worktree of the agents
    repo (its common git dir is the agents repo's); else None."""
    if not (target / ".git").exists():
        return None
    common = _gitout(target, "rev-parse", "--path-format=absolute", "--git-common-dir")
    mine = _gitout(agents_dir, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode or mine.returncode:
        return None
    if Path(common.stdout.strip()).resolve() != Path(mine.stdout.strip()).resolve():
        return None
    head = _gitout(target, "symbolic-ref", "--short", "-q", "HEAD")
    return head.stdout.strip() or None


def _has_ref(agents_dir: Path, ref: str) -> bool:
    return _gitout(agents_dir, "show-ref", "--verify", "--quiet", ref).returncode == 0


def _move_into(src: Path, dst: Path) -> None:
    """Move ``src``'s entries into ``dst``: a file replaces, a directory merges."""
    for entry in list(src.iterdir()):
        target = dst / entry.name
        if entry.name == ".git":
            continue
        if entry.is_dir() and not os.path.islink(str(entry)) and target.is_dir():
            _move_into(entry, target)
            try:
                entry.rmdir()
            except OSError:
                pass
            continue
        if target.is_dir() and not os.path.islink(str(target)):
            shutil.rmtree(str(target))
        elif target.exists() or os.path.islink(str(target)):
            target.unlink()
        shutil.move(str(entry), str(target))


def _link_branch(project_dir: Path, agents_dir: Path, name: str, *, force: bool,
                 dry_run: bool, log) -> str:
    """Make ``<project>/.agents`` a worktree of the git repo ``agents_dir`` (the
    agents repo, or the repo ``--store-repo`` names) on branch ``name``.

    The branch is the local one, else ``origin/<name>`` (tracked), else a new
    orphan branch seeded with ignore rules. A real ``.agents`` is adopted: its
    files are moved into the worktree (a file both have keeps the project's)
    and committed. A symlink (the directory layout's) is replaced, its store's
    files carried over the same way."""
    target = project_dir / ".agents"
    have = _worktree_branch(target, agents_dir)
    if have == name:
        log("linked (already): %s/.agents is the %s branch", project_dir.name, name)
        _warn_gitignore(project_dir, log)
        _report_left_out(target, agents_dir, log)
        return name
    if have is not None or (target.is_dir() and not _is_link(target)
                            and (target / ".git").exists()):
        if not force:
            log("skip: %s/.agents is a checkout of %s; re-run with --force to back it "
                "up and check out the %s branch", project_dir.name, have or "another repo", name)
            return name

    if not _is_link(target) and target.is_dir():
        n_tracked = _tracked_agents_files(project_dir)
        if n_tracked:
            raise SystemExit(
                "error: %s/.agents has %d file(s) tracked by this repo; linking "
                "would delete them from it -- do not link it." % (project_dir.name, n_tracked))

    if _has_origin(agents_dir):
        _gitout(agents_dir, "fetch", "--quiet", "origin", name)
    if dry_run:
        log("[dry-run] would check out branch %s at %s/.agents", name, project_dir.name)
        return name

    # Move what is there aside; its files come back on top of the branch. A git
    # checkout is someone else's repository: it is backed up whole, .git and
    # all, and never adopted or deleted.
    carried = None
    if _is_link(target):
        carried = _unlink_store(project_dir, log)
    elif target.exists() and (target / ".git").exists():
        backup = _next_backup(project_dir)
        shutil.move(str(target), str(backup))
        log("force: backed up git checkout %s/.agents -> %s", project_dir.name, backup.name)
    elif target.exists():
        carried = _next_backup(project_dir)
        shutil.move(str(target), str(carried))
        log("adopting %s/.agents (moved aside to %s)", project_dir.name, carried.name)

    if _has_ref(agents_dir, "refs/heads/" + name):
        res = _gitout(agents_dir, "worktree", "add", str(target), name)
    elif _has_ref(agents_dir, "refs/remotes/origin/" + name):
        res = _gitout(agents_dir, "worktree", "add", "--track", "-b", name, str(target),
                      "origin/" + name)
    else:
        res = _gitout(agents_dir, "worktree", "add", "--orphan", "-b", name, str(target))
    if res.returncode:
        if carried is not None and carried != target and carried.parent == project_dir:
            shutil.move(str(carried), str(target))  # put the old copy back
        raise SystemExit("error: git worktree add failed: %s" % res.stderr.strip())
    log("checked out branch %s at %s/.agents", name, project_dir.name)

    gi = target / ".gitignore"
    if not gi.exists():
        with open(gi, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(branch_ignore_lines(log)) + "\n")
    if carried is not None and carried.exists():
        _move_into(carried, target)
        if carried.parent == project_dir:
            shutil.rmtree(str(carried), ignore_errors=True)
    _gitout(target, "add", "-A")
    if _gitout(target, "status", "--porcelain").stdout.strip():
        _gitout(target, "commit", "-q", "-m", "chore: %s's .agents adopted onto its branch" % name)
        log("committed the adopted files on %s", name)
    _warn_gitignore(project_dir, log)
    _report_left_out(target, agents_dir, log)
    return name


# --------------------------------------------------------------------------- #
# A store on another repository: the project's own (``self``), another local
# git repo, or a URL (a team account's repo). Recorded per project in the
# agents repo, so every machine links the project the same way.
# --------------------------------------------------------------------------- #

#: ``--store-repo self``: a branch of the project's own repository.
SELF_REPO = "self"
#: The branch a ``self`` store uses unless ``--store-branch`` names another.
SELF_BRANCH = "agents"
#: Where the choice is recorded, under the agents dir (synced on its main branch).
RECORD_PATH = ("dotagents", "projects.toml")


def _record_file(agents_dir: Path) -> Path:
    return Path(agents_dir).joinpath(*RECORD_PATH)


def _read_records(agents_dir: Path) -> dict:
    path = _record_file(agents_dir)
    if not path.is_file():
        return {}
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:  # Python < 3.11
        import tomli as tomllib  # type: ignore[no-redef]
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    stores = data.get("stores")
    return stores if isinstance(stores, dict) else {}


def store_record(agents_dir: Path, name: str) -> "dict | None":
    """``{"repo": ..., "branch": ...}`` recorded for project ``name``, or None.
    An empty ``repo`` means the agents repo itself."""
    entry = _read_records(agents_dir).get(name)
    if not isinstance(entry, dict):
        return None
    return {"repo": str(entry.get("repo") or ""), "branch": str(entry.get("branch") or "")}


def write_store_record(agents_dir: Path, name: str, repo: str, branch: str) -> Path:
    """Record (or replace) where project ``name``'s store lives."""
    import json

    records = _read_records(agents_dir)
    records[name] = {"repo": repo, "branch": branch}
    lines = [
        "# Where each project's .agents store lives, written by",
        "# `private-sync link --store-repo/--store-branch`. `repo` is \"self\"",
        "# (the project's own repository), a git URL, or empty for this repository;",
        "# `branch` is the store's branch there.",
        "",
    ]
    for key in sorted(records):
        entry = records[key]
        lines += ["[stores.%s]" % json.dumps(key),
                  "repo = %s" % json.dumps(str(entry.get("repo") or "")),
                  "branch = %s" % json.dumps(str(entry.get("branch") or "")), ""]
    path = _record_file(agents_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    return path


def _default_branch(repo: str, name: str) -> str:
    return SELF_BRANCH if repo == SELF_REPO else name


def _repo_dir(project_dir: Path, repo: str) -> "Path | None":
    """The local git repo ``repo`` names (``self``: the project's own), or None
    when ``repo`` is a URL to clone."""
    if repo == SELF_REPO:
        top = _gitout(project_dir, "rev-parse", "--show-toplevel")
        if top.returncode:
            raise SystemExit("error: --store-repo self needs %s to be a git repository"
                             % project_dir)
        return Path(top.stdout.strip())
    local = Path(repo).expanduser()
    if local.is_dir() and (local / ".git").exists():
        return local.resolve()
    return None


def _origin_url(target: Path) -> "str | None":
    res = _gitout(target, "remote", "get-url", "origin")
    return res.stdout.strip() if res.returncode == 0 else None


def _same_url(a: str, b: str) -> bool:
    def norm(url: str) -> str:
        url = url.strip().rstrip("/")
        return url[:-4] if url.endswith(".git") else url
    return norm(a) == norm(b)


def _link_clone(project_dir: Path, url: str, branch: str, *, force: bool,
                dry_run: bool, log) -> None:
    """Make ``<project>/.agents`` a clone of ``url`` on ``branch`` (tracking
    ``origin/<branch>`` when it exists, else a new orphan branch). A real
    ``.agents`` is adopted onto it; a git checkout of anything else is backed
    up whole with ``--force``, never adopted."""
    target = project_dir / ".agents"
    is_link = _is_link(target)
    if not is_link and target.is_dir() and (target / ".git").exists():
        head = _gitout(target, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
        origin = _origin_url(target)
        if origin and _same_url(origin, url) and head == branch:
            log("linked (already): %s/.agents is %s on %s", project_dir.name, url, branch)
            _report_left_out(target, target, log)
            return
        if not force:
            log("skip: %s/.agents is a checkout of %s; re-run with --force to back it up "
                "and clone the store", project_dir.name, origin or "another repo")
            return
    if not is_link and target.is_dir():
        n_tracked = _tracked_agents_files(project_dir)
        if n_tracked:
            raise SystemExit(
                "error: %s/.agents has %d file(s) tracked by this repo; linking "
                "would delete them from it -- do not link it." % (project_dir.name, n_tracked))
    if dry_run:
        log("[dry-run] would clone %s (branch %s) at %s/.agents", url, branch, project_dir.name)
        return

    carried = None
    if is_link:
        carried = _unlink_store(project_dir, log)
    elif target.exists() and (target / ".git").exists():
        backup = _next_backup(project_dir)
        shutil.move(str(target), str(backup))
        log("force: backed up git checkout %s/.agents -> %s", project_dir.name, backup.name)
    elif target.exists():
        carried = _next_backup(project_dir)
        shutil.move(str(target), str(carried))
        log("adopting %s/.agents (moved aside to %s)", project_dir.name, carried.name)

    res = subprocess.run(["git", "clone", "--quiet", url, str(target)],
                         capture_output=True, text=True, check=False)
    if res.returncode:
        if carried is not None and carried.parent == project_dir:
            shutil.move(str(carried), str(target))  # put the old copy back
        raise SystemExit("error: git clone of %s failed: %s" % (url, res.stderr.strip()))
    if _has_ref(target, "refs/remotes/origin/" + branch):
        res = _gitout(target, "checkout", "-q", "-B", branch, "--track", "origin/" + branch)
    else:
        res = _gitout(target, "checkout", "-q", "--orphan", branch)
        _gitout(target, "rm", "-rfq", ".")  # an orphan starts empty, not as main's copy
    if res.returncode:
        raise SystemExit("error: git checkout of %s failed: %s" % (branch, res.stderr.strip()))
    log("cloned %s (branch %s) at %s/.agents", url, branch, project_dir.name)

    gi = target / ".gitignore"
    if not gi.exists():
        with open(gi, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(branch_ignore_lines(log)) + "\n")
    if carried is not None and carried.exists():
        _move_into(carried, target)
        if carried.parent == project_dir:
            shutil.rmtree(str(carried), ignore_errors=True)
    _gitout(target, "add", "-A")
    if _gitout(target, "status", "--porcelain").stdout.strip():
        _gitout(target, "commit", "-q", "-m", "chore: the project's .agents adopted onto %s" % branch)
        log("committed the adopted files on %s", branch)
    _report_left_out(target, target, log)


def link_store_repo(project_dir: Path, agents_dir: Path, name: str, repo: str,
                    branch: str, *, force: bool, dry_run: bool, record: bool, log) -> str:
    """Link ``<project>/.agents`` to a store on ``repo`` (``""`` = the agents
    repo, ``self``, a local git repo, or a URL), on ``branch``, and record the
    choice in the agents repo when ``record``."""
    branch = branch or _default_branch(repo, name)
    check = subprocess.run(["git", "check-ref-format", "--branch", branch],
                           capture_output=True, text=True, check=False)
    if check.returncode:
        raise SystemExit("error: %r is not a valid git branch name (no part of it may "
                         "start with '.', e.g. '.agents'); pick another with "
                         "--store-branch" % branch)
    if not repo:
        _link_branch(project_dir, agents_dir, branch, force=force, dry_run=dry_run, log=log)
    else:
        local = _repo_dir(project_dir, repo)
        if local is not None:
            _link_branch(project_dir, local, branch, force=force, dry_run=dry_run, log=log)
        else:
            _link_clone(project_dir, repo, branch, force=force, dry_run=dry_run, log=log)
            _warn_gitignore(project_dir, log)
    if record and not dry_run:
        path = write_store_record(agents_dir, name, repo, branch)
        log("recorded: %s's store is %s, branch %s (%s)", name,
            repo or "the agents repo", branch, path)
    return name


def _store_branch_target(project_dir: Path, agents_dir: Path, name: str) -> "str | None":
    """The branch to sync when ``<project>/.agents`` is the store its record
    names (a worktree or clone on the recorded branch), else None."""
    record = store_record(agents_dir, name)
    target = project_dir / ".agents"
    if record is None or not (target / ".git").exists():
        return None
    head = _gitout(target, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    wanted = record["branch"] or _default_branch(record["repo"], name)
    return head if head and head == wanted else None


def _pull_failure(res) -> str:
    return ((res.stderr or "").strip().splitlines() or [""])[-1]


class _Stopped(Exception):
    """A folder that must not be committed to or pushed as it is; the message says what to do."""


def _rebasing(target: Path) -> bool:
    out = _git(target, "rev-parse", "--git-path", "rebase-merge", "--git-path", "rebase-apply/rebasing",
               capture=True).stdout or ""
    return any((Path(target) / line).exists() for line in out.splitlines() if line)


def _unmerged(target: Path) -> bool:
    return bool((_git(target, "ls-files", "-u", capture=True).stdout or "").strip())


def _checked_out(target: Path) -> "str | None":
    """The branch checked out in ``target``, or None on a detached HEAD."""
    head = _git(target, "symbolic-ref", "--short", "-q", "HEAD", capture=True).stdout.strip()
    if not head and _rebasing(target):
        raise _Stopped("a rebase is in progress in %s; finish it (`git -C %s rebase --continue`) or undo it "
                       "(`rebase --abort`), then sync again" % (target, target))
    if _unmerged(target):
        raise _Stopped("%s has unmerged files; resolve them (`git -C %s status`), then sync again"
                       % (target, target))
    return head or None


def _remote_branch(target: Path, branch: str) -> "tuple[str, str] | None":
    """``(remote, branch there)`` for a local branch: its upstream, else the same name on ``origin``.
    None without such a remote."""
    remotes = (_git(target, "remote", capture=True).stdout or "").split()
    out = _git(target, "for-each-ref", "--format=%(upstream:remotename) %(upstream:remoteref)",
               "refs/heads/" + branch, capture=True).stdout or ""
    remote, _, ref = out.strip().partition(" ")
    if remote in remotes and ref.startswith("refs/heads/"):
        return remote, ref[len("refs/heads/"):]
    return ("origin", branch) if "origin" in remotes else None


def _autostash(target: Path, commit: str) -> "tuple[str, str] | None":
    """``(stash@{n}, id)`` of the work git set aside for a pull that started at ``commit``. The stash
    is shared by every worktree, so the entry is known by what it was made on."""
    out = _git(target, "stash", "list", "--format=%gd %H %P %gs", capture=True).stdout or ""
    for line in out.splitlines():
        fields = line.split()
        if len(fields) > 3 and fields[2] == commit and fields[-1] == "autostash":
            return fields[0], fields[1]
    return None


def _put_back(target: Path, before: str) -> bool:
    """Undo a pull whose uncommitted work did not fit on top of it: the branch at ``before`` again,
    with that work in the folder."""
    entry = _autostash(target, before)
    if entry is None:
        return False
    if _git(target, "reset", "-q", "--hard", before, capture=True).returncode:
        return False
    if _git(target, "stash", "apply", "-q", entry[1], capture=True).returncode:
        return False
    entry = _autostash(target, before)
    if entry is not None:
        _git(target, "stash", "drop", "-q", entry[0], capture=True)
    return True


def _clear_cut_off_rebase(target: Path, log) -> None:
    """Clear what a git killed at the start of a rebase leaves: a state folder without ``head-name``,
    which ``rebase --abort`` refuses and which fails every later rebase. The uncommitted work it had
    set aside goes back into the folder, or stays in the stash list when the files changed since."""
    out = _git(target, "rev-parse", "--git-path", "rebase-merge", capture=True).stdout or ""
    state = Path(target) / out.strip()
    # A minute, since another sync's rebase looks the same for a moment as it starts.
    if not out.strip() or not state.is_dir() or (state / "head-name").exists() \
            or time.time() - state.stat().st_mtime < 60:
        return
    kept = state / "autostash"
    commit = kept.read_text(encoding="utf-8").strip() if kept.is_file() else ""
    if _git(target, "rebase", "--quit", capture=True).returncode:
        return
    log("note: cleared a rebase that was cut off as it started")
    if not commit:
        return
    if _git(target, "diff", "--quiet", commit, capture=True).returncode:
        base = _git(target, "rev-parse", commit + "^1", "HEAD", capture=True).stdout.split()
        if len(set(base)) != 1 or _git(target, "stash", "apply", "-q", commit, capture=True).returncode:
            log("note: the work it had set aside is in `git -C %s stash list` (%s)", target, commit[:9])
            return
    for line in (_git(target, "stash", "list", "--format=%gd %H", capture=True).stdout or "").splitlines():
        entry, _, found = line.partition(" ")
        if found == commit:
            _git(target, "stash", "drop", "-q", entry, capture=True)
            return


def _pull(target: Path, remote: str, branch: str, *, config_args, auth_env, log) -> None:
    """Rebase what ``target`` has checked out onto ``branch`` of ``remote``.

    A remote that cannot be reached, or has no such branch, is said and is no failure. When the two
    cannot be put together the pull is undone (no rebase in progress, the uncommitted work back in
    the folder) and :class:`_Stopped` is raised."""
    _clear_cut_off_rebase(target, log)
    before = _git(target, "rev-parse", "-q", "--verify", "HEAD", capture=True).stdout.strip()
    log("git pull --rebase --autostash %s %s", remote, branch)
    # Not `git pull`: it takes the commit from FETCH_HEAD, which two syncs at the same moment both write.
    ref = "refs/remotes/%s/%s" % (remote, branch)
    fetch = ("fetch", "-q", "--no-write-fetch-head", remote, "+refs/heads/%s:%s" % (branch, ref))
    res = _git(target, *fetch, capture=True, config_args=config_args, env=auth_env)
    if res.returncode and "cannot lock ref" in (res.stderr or ""):
        res = _git(target, *fetch, capture=True, config_args=config_args, env=auth_env)
    if res.returncode == 0:
        res = _git(target, "rebase", "-q", "--autostash", "--fork-point", ref, capture=True)
    undone = True
    if res.returncode and _rebasing(target):
        undone = _git(target, "rebase", "--abort", capture=True).returncode == 0
    elif _unmerged(target):
        undone = _put_back(target, before)
    elif res.returncode == 0:
        return
    else:
        asked = 124 if res.returncode == 124 else _git(
            target, "ls-remote", "--exit-code", "--heads", remote, "refs/heads/" + branch, capture=True,
            config_args=config_args, env=auth_env).returncode
        if asked == 2:
            log("note: %s has no branch %s; nothing to pull", remote, branch)
            return
        if asked:
            log("note: pull of %s skipped/failed (%s)", branch, _pull_failure(res))
            return
        raise _Stopped("the pull of %s/%s into %s failed and changed nothing: %s; sync again"
                       % (remote, branch, target, _pull_failure(res)))
    if not undone:
        raise _Stopped("%s could not be rebased onto %s/%s, nor put back as it was; see `git -C %s status` "
                       "and `git -C %s stash list`" % (target, remote, branch, target, target))
    raise _Stopped("%s could not be rebased onto %s/%s; the pull was undone and the files there are as they "
                   "were. Commit your changes, run `git -C %s pull --rebase %s %s`, resolve what conflicts, "
                   "then sync again" % (target, remote, branch, target, remote, branch))


def _push(target: Path, local: str, remote: str, branch: str, *, config_args, auth_env, log):
    """Push ``local``; when another process pushed first (rejected), rebase onto it and push again,
    twice at most. Returns the last result."""
    args = ("push", "-u", remote, "%s:refs/heads/%s" % (local, branch))
    log("git push -u %s %s", remote, branch)
    res = _git(target, *args, capture=True, config_args=config_args, env=auth_env)
    for _ in range(2):
        text = (res.stderr or "").lower()
        if res.returncode == 0 or "rejected" not in text and "non-fast-forward" not in text:
            break
        log("note: push raced another; rebasing and retrying")
        _pull(target, remote, branch, config_args=config_args, auth_env=auth_env, log=log)
        res = _git(target, *args, capture=True, config_args=config_args, env=auth_env)
    return res


def _sync_repo(target: Path, message: str, *, pull: bool, push: bool, config_args, auth_env, log,
               before_add=None) -> int:
    """Pull, commit and push the branch checked out in ``target``. ``before_add`` is called after the
    pull. 1 when the folder could not be synced as it is, which ``log`` says; else 0."""
    try:
        local = _checked_out(target)
        there = _remote_branch(target, local) if local and (pull or push) else None
        if local is None:
            log("WARN: %s has a detached HEAD: nothing is pulled or pushed; check a branch out there to sync it",
                target)
        if there and pull:
            _pull(target, *there, config_args=config_args, auth_env=auth_env, log=log)
        if before_add is not None:
            before_add()
        _report_left_out(target, target, log)
        _git(target, "add", "-A")
        if (_git(target, "status", "--porcelain", capture=True).stdout or "").strip():
            log("git commit -m %r (%s)", message, local or "detached HEAD")
            _git(target, "commit", "-m", message)
        else:
            log("nothing to commit")
        if there and push:
            res = _push(target, local, *there, config_args=config_args, auth_env=auth_env, log=log)
            if res.returncode != 0:
                log("WARN: git push of %s failed: %s", local, (res.stderr or "").strip())
    except _Stopped as exc:
        log("WARN: %s", exc)
        return 1
    return 0


def pull_store(agents_dir, logger=None) -> int:
    """Pull the branch checked out in ``agents_dir``, as a sync does, without committing or pushing.
    1 when it could not be rebased (undone, and said through ``logger``), else 0."""
    log = _Log(logger)
    target = Path(agents_dir).expanduser().resolve()
    config_args, auth_env, auth_tmp = _agents_git_auth(log)
    try:
        local = _checked_out(target)
        there = _remote_branch(target, local) if local else None
        if local is None:
            log("note: %s has a detached HEAD; nothing is pulled", target)
        if there:
            _pull(target, *there, config_args=config_args, auth_env=auth_env, log=log)
    except _Stopped as exc:
        log("WARN: %s", exc)
        return 1
    finally:
        _drop_auth(auth_tmp)
    return 0


def _drop_auth(auth_tmp) -> None:
    if auth_tmp:
        try:
            os.unlink(auth_tmp)
        except OSError:
            pass


def sync_worktree(target, message: str, *, pull: bool = True, push: bool = True, logger=None) -> int:
    """Commit and push one linked store worktree on its own branch, with the token auth."""
    log = _Log(logger)
    config_args, auth_env, auth_tmp = _agents_git_auth(log)
    try:
        return _sync_repo(Path(target), message, pull=pull, push=push,
                          config_args=config_args, auth_env=auth_env, log=log)
    finally:
        _drop_auth(auth_tmp)


def _warn_gitignore(project_dir: Path, log) -> None:
    if not _gitignore_excludes_agents(project_dir):
        log(
            "WARN: %s/.gitignore does not exclude .agents -- add a '.agents' line "
            "(no trailing slash, so it also covers the symlink) so the link is never "
            "committed to the project repo",
            project_dir.name,
        )


#: First line of the block ``ensure_store_gitignore`` writes. Its presence is
#: what stops the block being written again, so the rest can be edited freely.
STORE_IGNORE_MARK = "# dotagents private-sync: defaults for a store kept in git"

#: What a store's own repository should not carry: throwaway directories (in
#: the store and in every project store), caches, hidden files, and the
#: machine-local override files. The ``!`` lines keep the dot-files a store
#: and its installed overlays need tracked.
STORE_IGNORE_DEFAULTS = (
    "scratch/",
    "tmp/",
    "__pycache__/",
    ".*",
    "!.gitignore",
    "!.gitattributes",
    "!.gitkeep",
    "!.ignore",
    "!.dotagents-install.json",
    "*.local.*",
    "local.env",
)


#: Second line of a block written under a policy; a block without it is an earlier one (``allow-all``).
POLICY_LINE = "# policy: "


def ensure_store_gitignore(agents_dir: Path, *, dry_run: bool = False, log=None) -> bool:
    """Give a git-kept store its default ignore rules, once. True when written.

    Under the default policy (``deny-all``, see ``IGNORE_POLICY_ENV``) the block ignores everything
    except the file types it names, and is written *above* the file's own rules, so a rule the store
    already has still wins. Under ``allow-all`` it is the earlier block: it keeps everything it does
    not list, and follows the file's own rules.

    A file that already carries ``STORE_IGNORE_MARK`` is left alone, whatever its other lines say:
    removing a rule from the block, or adding a ``!`` exception after it, is how a store opts out of
    one. One written before policies existed gets a one-line notice through ``log``. A file without
    the mark that already ignores everything (a ``*`` line) is the owner's own deny-all and is left
    alone too. The file keeps the line ending it has.
    """
    path = Path(agents_dir) / ".gitignore"
    try:
        existing = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        existing = ""
    lines = existing.splitlines()
    if any(line.strip() == STORE_IGNORE_MARK for line in lines):
        if log and not any(line.startswith(POLICY_LINE) for line in lines):
            log("gitignore: %s has the allow-all block of earlier versions, which keeps every file "
                "it does not list; delete it from the line '%s' on to be given the default, which "
                "keeps only named file types", path, STORE_IGNORE_MARK)
        return False
    if any(line.strip() == "*" for line in lines):
        return False
    policy = ignore_policy(log)
    if log:
        log("gitignore: adding the store defaults (%s) to %s", policy, path)
    if dry_run:
        return True
    newline = "\r\n" if "\r\n" in existing else "\n"
    block = [
        STORE_IGNORE_MARK,
        POLICY_LINE + policy,
        "# Written once by `private-sync sync`. Edit it as you like; keep the first",
        "# line so it is not written again.",
    ]
    if policy == "deny-all":
        block += ["# Everything is ignored except the file types named below: add a `!pattern` "
                  "line to keep another.", *_kept_rules()]
        text = newline.join(block) + newline
        if existing:
            text += newline + existing
    else:
        block += list(STORE_IGNORE_DEFAULTS)
        prefix = existing
        if prefix and not prefix.endswith(("\n", "\r")):
            prefix += newline
        if prefix:
            prefix += newline
        text = prefix + newline.join(block) + newline
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return True


#: Git settings every call of the sync path runs under. Maintenance (`gc --auto`, which a pull or a
#: commit starts on its own) is its own explicit step, in ``_bgsync``: inside a sync it repacks a
#: large store for minutes.
NO_MAINTENANCE = ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]

#: Seconds a git call may run before its process tree is ended (exit 124); None is no bound. Set
#: by the background runner from the ``git_timeout`` setting.
git_timeout: "Optional[float]" = None
#: Called as ``step_hook(label, seconds, returncode)`` after each git call, so a log can say which
#: step was slow.
step_hook = None

_NO_WINDOW = 0x08000000


def _kill_tree(proc: "subprocess.Popen") -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _git(
    agents_dir: Path,
    *args: str,
    capture: bool = False,
    config_args: "Optional[list[str]]" = None,
    env: "Optional[dict]" = None,
    maintenance: bool = False,
):
    """Run git in ``agents_dir``. Never waits on a terminal (standard input is closed), ends
    the whole process tree at :data:`git_timeout`, and runs without auto-maintenance unless
    ``maintenance`` (the explicit maintenance step)."""
    import time

    run_env = {**os.environ, **env} if env else None
    command = ["git", *([] if maintenance else NO_MAINTENANCE), *(config_args or []),
               "-C", str(agents_dir), *args]
    options: dict = {"stdin": subprocess.DEVNULL, "env": run_env, "encoding": "utf-8", "errors": "replace"}
    if capture:
        options.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if os.name == "nt":
        options["creationflags"] = _NO_WINDOW
    elif git_timeout is not None:
        options["start_new_session"] = True  # its own group, so a timeout ends git's helpers too
    started = time.monotonic()
    proc = subprocess.Popen(command, **options)
    try:
        out, err = proc.communicate(timeout=git_timeout)
        result = subprocess.CompletedProcess(command, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        result = subprocess.CompletedProcess(
            command, 124, "", "git %s timed out after %ds" % (args[0] if args else "", git_timeout or 0))
    if step_hook is not None:
        step_hook("git " + (args[0] if args else ""), time.monotonic() - started, result.returncode)
    return result


def _has_origin(agents_dir: Path) -> bool:
    res = _git(agents_dir, "remote", capture=True)
    return "origin" in (res.stdout or "").split()


# Credential helper snippet: reads the PAT from the environment at auth time, so
# the token is never written to .git/config or any file on disk. Mirrors
# overlays/private-sync/hooks/_agents-git-auth.sh.
_GITHUB_CRED_HELPER = (
    '!f() { printf "username=x-access-token\\npassword=%s\\n" '
    '"$DOTAGENTS_AGENTS_TOKEN"; }; f'
)


def _github_proxy_rewrite_active() -> bool:
    """True when a global ``url.<other>.insteadOf https://github.com/...`` rewrite
    is in effect -- a hosted runner routing github traffic to a scoped in-session
    proxy that will not serve an out-of-scope private repo (403). SSH->HTTPS
    convenience rewrites have ``git@``/``ssh://`` values, so they don't match."""
    res = subprocess.run(
        ["git", "config", "--get-regexp", r"^url\..*\.insteadof$"],
        capture_output=True, text=True, check=False,
    )
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip().lower().startswith("https://github.com"):
            return True
    return False


def _agents_git_auth(log) -> "tuple[list[str], Optional[dict], Optional[str]]":
    """Authenticate the private agents repo directly against github.com when
    ``DOTAGENTS_AGENTS_TOKEN`` is set, so a standalone ``private-sync sync`` reaches
    the repo the same way the private-sync Stop hook does (it sources
    ``_agents-git-auth.sh``; a direct CLI run never did, so it 403'd through the
    scoped proxy). Returns ``(config_args, env_overlay, tmp_cfg_path)``:

    * no token -> ``([], None, None)`` (no-op; ordinary git).
    * token, no github->proxy rewrite (e.g. a local machine) -> a per-command
      credential helper via ``-c`` (no global-config mutation).
    * token + rewrite active (hosted runner) -> an isolated git config that
      BYPASSES the rewrite so the token authenticates directly against github.com,
      returned as a ``GIT_CONFIG_GLOBAL`` env overlay plus the temp file to unlink.
    """
    if not os.environ.get("DOTAGENTS_AGENTS_TOKEN"):
        return [], None, None

    if not _github_proxy_rewrite_active():
        return (
            ["-c", "credential.https://github.com.helper=" + _GITHUB_CRED_HELPER,
             "-c", "credential.https://github.com.useHttpPath=false"],
            None,
            None,
        )

    def _cur(key: str) -> str:
        r = subprocess.run(["git", "config", key], capture_output=True, text=True,
                           check=False)
        return (r.stdout or "").strip()

    # Preserve the effective identity so a rebase/commit under the isolated config
    # still has a committer.
    name = _cur("user.name") or "dotagents"
    email = _cur("user.email") or "dotagents@localhost"

    fd, cfg = tempfile.mkstemp(prefix="dotagents-git-", suffix=".cfg")
    os.close(fd)

    def _set(key: str, val: str) -> None:
        subprocess.run(["git", "config", "--file", cfg, key, val], check=False)

    _set("credential.https://github.com.helper", _GITHUB_CRED_HELPER)
    _set("credential.https://github.com.useHttpPath", "false")
    _set("init.defaultBranch", "main")
    _set("user.name", name)
    _set("user.email", email)
    # Re-terminated-TLS proxies need the CA bundle; fall back to the system trust
    # store when none of these point at a readable file.
    for ca in (os.environ.get("GIT_SSL_CAINFO"), os.environ.get("SSL_CERT_FILE"),
               os.environ.get("CURL_CA_BUNDLE"), os.environ.get("REQUESTS_CA_BUNDLE"),
               "/root/.ccr/ca-bundle.crt",
               os.path.join(os.environ.get("HOME", ""), ".ccr/ca-bundle.crt")):
        if ca and os.path.isfile(ca):
            _set("http.sslCAInfo", ca)
            break

    log("github.com git is rewritten to an in-session proxy; bypassing it for token auth")
    return [], {"GIT_CONFIG_GLOBAL": cfg, "GIT_CONFIG_SYSTEM": "/dev/null"}, cfg


#: Hook script run by ``sync`` instead of the built-in git path, if present.
#: Tried in order; the first executable one wins.
SYNC_HOOK_NAMES = ("sync", "sync.sh", "sync.cmd", "sync.bat")


def _find_sync_hook(agents_dir: Path) -> "Path | None":
    """Locate a ``hooks/sync`` script. A user's own ``<agents_dir>/hooks/`` wins;
    otherwise an installed overlay may provide one at
    ``<agents_dir>/overlays/<name>/hooks/`` (e.g. private-sync). This keeps hook
    discovery working now that overlays install into ``overlays/<name>/`` dirs
    rather than flat-copying into ``<agents_dir>/``."""
    search_dirs = [agents_dir / "hooks"]
    overlays_root = agents_dir / "overlays"
    if overlays_root.is_dir():
        search_dirs.extend(
            sorted(d / "hooks" for d in overlays_root.iterdir() if d.is_dir())
        )
    for hooks in search_dirs:
        if not hooks.is_dir():
            continue
        for name in SYNC_HOOK_NAMES:
            cand = hooks / name
            if cand.is_file():
                return cand
    return None


def _run_sync_hook(agents_dir: Path, *, message: str, dry_run: bool, log) -> "int | None":
    """Run ``<agents_dir>/hooks/sync`` if it exists; return its exit code, else None.

    Transport is not this tool's concern -- git is only the bundled default. A hook
    lets the store reach other machines however the user wants (or not at all).
    It receives the store path as ``$1`` and the message as ``$2``, plus
    ``AGENTS_HOME`` / ``AGENTS_SYNC_MESSAGE`` in the environment.
    A non-zero exit is reported and returned; it does NOT fall through to git,
    since a failed hook means the user's own sync failed."""
    hook = _find_sync_hook(agents_dir)
    if hook is None:
        return None

    log("sync hook: %s", hook)
    if dry_run:
        log("[dry-run] would run %s %s %r", hook.name, agents_dir, message)
        return 0

    env = dict(os.environ)
    env["AGENTS_HOME"] = str(agents_dir)
    env["AGENTS_SYNC_MESSAGE"] = message
    cmd = [str(hook), str(agents_dir), message]
    if hook.suffix.lower() in (".sh", "") and os.name == "nt":
        # .sh (and extensionless) are not directly executable on Windows.
        cmd = ["sh"] + cmd
    try:
        res = subprocess.run(cmd, cwd=str(agents_dir), env=env)
    except OSError as exc:
        log("sync hook failed to start (%s); falling back to the built-in git path", exc)
        return None
    if res.returncode != 0:
        log("sync hook exited %d", res.returncode)
    return res.returncode


def sync_agents(
    agents_dir,
    *,
    message: str = "sync",
    project_dir=None,
    name: Optional[str] = None,
    store_dir: "str | os.PathLike | None" = None,
    remote: Optional[str] = None,
    pull: bool = True,
    push: bool = True,
    dry_run: bool = False,
    main: bool = True,
    logger=None,
) -> int:
    """Sync the agents store: copy a copy-mode project's ``.agents`` back into it,
    then hand off to whatever moves it between machines.

    Symlinked projects need no copy-back (their ``.agents`` *is* the store).

    Transport is **not** this tool's concern. If ``<agents_dir>/hooks/sync`` exists
    it owns that step entirely and its exit code is returned. Otherwise the bundled
    git path runs (``pull --rebase`` / commit / push) as a convenient default --
    with ``--remote`` on a non-git ``agents_dir``, ``git init`` + set ``origin``
    first, making first-time bootstrap a single command. Neither is required: a
    store that never leaves the machine is a valid setup.

    The git path pulls and pushes the branch checked out in ``agents_dir`` (its upstream, else
    ``origin/<branch>``), so a project's worktree given as ``agents_dir`` syncs on its own branch.
    Returns non-zero when a pull could not be rebased: it is undone and nothing is committed.

    ``main=False`` syncs only the project's own branch worktree, not the agents dir's own
    branch or ``hooks/sync`` (the caller already did, for another project of the same run)."""
    log = _Log(logger)
    agents_dir = Path(agents_dir).expanduser().resolve()

    # Copy-back reconciles copy mode, which is this tool's own mess to clean up:
    # `link --copy` mirrors store -> project when symlinking isn't available, so
    # the two diverge as soon as the project's copy is edited. This folds those
    # edits back. A symlinked project has no divergence and needs none of it.
    branch_target = None
    if project_dir is not None:
        project_dir = Path(project_dir).expanduser().resolve()
        linked = False
        if name is None:
            linked, main_dir = _linked_worktree(project_dir)
            if main_dir is not None and _is_link_to(project_dir / ".agents", main_dir / ".agents"):
                project_dir, linked = main_dir, False  # its store is the main checkout's
        target = project_dir / ".agents"
        project_branch = (_worktree_branch(target, agents_dir)
                          or _store_branch_target(project_dir, agents_dir,
                                                  resolve_name(project_dir, name)))
        if project_branch is not None:
            # Branch layout: the project's .agents is its own worktree; it is
            # committed and pushed on its branch below, after any hook.
            branch_target = target
        elif target.is_dir() and not _is_link(target):
            if linked and not project_store(agents_dir, project_dir.name, store_dir).exists():
                log("skip copy-back: %s is a linked git worktree without a store of its own", project_dir.name)
            elif (target / ".git").exists():
                # Same guard as link_project's adoption: a git checkout at
                # <project>/.agents belongs to something else; copying it back
                # would swallow it (and its .git) into the store.
                log(
                    "skip copy-back: %s/.agents is itself a git checkout; not "
                    "copying it into the store",
                    project_dir.name,
                )
            else:
                store = project_store(agents_dir, resolve_name(project_dir, name), store_dir)
                log("copy-back: %s/.agents -> %s", project_dir.name, store)
                if not dry_run:
                    store.mkdir(parents=True, exist_ok=True)
                    _copy_tree(target, store, overwrite=True)

    # Everything past this point is transport, which is left to the user's own setup: how
    # the store reaches other machines -- git, rsync, a cloud drive, nothing at
    # all -- is the user's choice. A hook takes it over entirely; the git path
    # below is only the bundled default.
    if not main:
        if branch_target is not None and not dry_run:
            return sync_worktree(branch_target, message, pull=pull, push=push, logger=logger)
        return 0

    hook_rc = _run_sync_hook(agents_dir, message=message, dry_run=dry_run, log=log)
    if hook_rc is not None:
        return hook_rc

    is_git = (agents_dir / ".git").exists()
    if not is_git:
        if remote is None:
            log(
                "WARN: %s is not a git repo, no sync hook, and no --remote given; "
                "nothing to sync. Add a hooks/sync script, or bootstrap git with "
                "`private-sync sync --remote <url>`.",
                agents_dir,
            )
            return 0
        log("git init: %s (origin=%s)", agents_dir, remote)
        if not dry_run:
            _git(agents_dir, "init")
            _git(agents_dir, "symbolic-ref", "HEAD", "refs/heads/main")
            _git(agents_dir, "remote", "add", "origin", remote)
    elif remote is not None and not _has_origin(agents_dir):
        log("git remote add origin %s", remote)
        if not dry_run:
            _git(agents_dir, "remote", "add", "origin", remote)

    def rules() -> None:
        # A worktree's branch is one project's store, with the rules it was given when it was made.
        if not ((agents_dir / ".git").is_file() and (agents_dir / ".gitignore").exists()):
            ensure_store_gitignore(agents_dir, dry_run=dry_run, log=log)

    if dry_run:
        rules()
        log("[dry-run] would git add -A && commit -m %r%s", message,
            " && push" if push else "")
        return 0

    # Auth for the network ops (pull/push): a direct `private-sync sync` isn't run
    # through the private-sync hook that would otherwise source the git-auth
    # bypass, so apply it here too. No-op unless DOTAGENTS_AGENTS_TOKEN is set.
    config_args, auth_env, auth_tmp = _agents_git_auth(log)
    options = {"pull": pull, "push": push, "config_args": config_args, "auth_env": auth_env, "log": log}
    try:
        failed = 0
        if branch_target is not None:
            failed = _sync_repo(branch_target, message, **options)
        # The rules are looked at after the pull, so a block another machine already pushed is seen
        # and not written twice; and before the add, so they shape this commit.
        return _sync_repo(agents_dir, message, before_add=rules, **options) or failed
    finally:
        _drop_auth(auth_tmp)
