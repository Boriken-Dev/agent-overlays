"""A store with one project worktree, built once per run and copied for each test: starting git is
the slow part of these tests, and copying files starts none."""
import os
import shutil
import subprocess
from pathlib import Path

GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}
UNSET = ("AGENTS_STORE_LAYOUT", "AGENTS_STORE_DIR", "AGENTS_STORE_IGNORE", "DOTAGENTS_AGENTS_TOKEN")


def git(cwd, *args, ok=True):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert not ok or res.returncode == 0, res.stderr
    return res.stdout.strip()


def put(root, rel, text="x\n"):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


class Logger:
    def __init__(self):
        self.lines = []

    def info(self, msg, *args):
        self.lines.append(msg % args if args else msg)

    @property
    def text(self):
        return "\n".join(self.lines)


def build(root):
    """``origin.git`` (``main``, and ``app``, which shares no history with it), ``agents`` (a clone on
    ``main``) and ``app/.agents`` (its worktree on ``app``); ``app`` is the project's repository and
    ``wt`` a linked worktree of it. ``refs/kept/theirs`` in the origin is a
    commit on top of ``app`` that rewrites ``notes.md``: see :meth:`Store.move_origin`."""
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(root / "origin.git")], check=True)
    agents = root / "agents"
    subprocess.run(["git", "clone", "-q", str(root / "origin.git"), str(agents)], check=True)
    put(agents, "AGENTS.md", "global\n")
    git(agents, "add", "-A")
    git(agents, "commit", "-q", "-m", "the global configuration")
    store = root / "app" / ".agents"
    git(agents, "worktree", "add", "-q", "--orphan", "-b", "app", str(store))
    put(root / "app", ".gitignore", ".agents\n")
    put(store, ".gitignore", "scratch/\n")
    put(store, "notes.md", "base\n")
    put(store, "other.md", "base\n")
    git(store, "add", "-A")
    git(store, "commit", "-q", "-m", "the project's notes")
    put(store, "notes.md", "theirs\n")
    put(store, "theirs.md", "theirs\n")
    git(store, "add", "-A")
    git(store, "commit", "-q", "-m", "theirs")
    git(store, "push", "-q", "origin", "app:refs/kept/theirs")
    git(store, "reset", "-q", "--hard", "HEAD^")
    git(store, "push", "-q", "-u", "origin", "app", "main")
    git(agents, "config", "remote.origin.url", "../origin.git")
    # The project is a repository too, with a linked worktree beside it.
    subprocess.run(["git", "init", "-q", "-b", "main", str(root / "app")], check=True)
    git(root / "app", "add", "-A")
    git(root / "app", "commit", "-q", "-m", "app")
    git(root / "app", "worktree", "add", "-q", "-b", "topic", str(root / "wt"))


class Store:
    def __init__(self, root):
        self.origin, self.agents, self.project = root / "origin.git", root / "agents", root / "app"
        self.store = self.project / ".agents"
        self.worktree = root / "wt"

    def move_origin(self):
        """Another machine pushed ``theirs`` to the project's branch."""
        git(self.origin, "update-ref", "refs/heads/app", "refs/kept/theirs")


def copy(template, root):
    shutil.copytree(str(template), str(root))
    store = Store(root)
    # The two files that tie a worktree to its repository hold absolute paths; so does the URL, which
    # git reads from the folder it runs in.
    for repo, worktree in ((store.agents, store.store), (store.project, store.worktree)):
        meta = next((repo / ".git" / "worktrees").iterdir())
        (worktree / ".git").unlink()  # hidden on Windows, where a hidden file is not opened for writing
        (worktree / ".git").write_bytes(("gitdir: %s\n" % meta.as_posix()).encode("utf-8"))
        (meta / "gitdir").write_bytes(("%s\n" % (worktree / ".git").as_posix()).encode("utf-8"))
    config = store.agents / ".git" / "config"
    config.write_bytes(config.read_bytes().replace(b"../origin.git", store.origin.as_posix().encode("utf-8")))
    return store
