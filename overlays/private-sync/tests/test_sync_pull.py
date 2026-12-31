"""Sync pulls and pushes the branch checked out in the folder it is given, and a pull that cannot be
rebased is undone: no rebase in progress, no commit, the files as they were."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _link
from _link import sync_agents
from storekit import Logger, git, put

ROOT = Path(__file__).resolve().parents[1]
SH = shutil.which("sh")


def heads(repo):
    return git(repo, "rev-parse", "HEAD")


def assert_as_it_was(store, before):
    assert git(store, "symbolic-ref", "--short", "HEAD", ok=False) == "app", "a rebase is in progress"
    assert heads(store) == before, "something was committed or rebased"
    assert git(store, "ls-files", "-u") == ""
    assert git(store, "stash", "list") == "", "the uncommitted work is back in the folder, not in the stash"


def test_the_folders_own_branch_is_pulled_and_pushed_not_the_origins_head(kit):
    kit.move_origin()
    main = git(kit.origin, "rev-parse", "main")
    put(kit.store, "mine.md")
    put(kit.store, "scratch/probe.txt")
    assert sync_agents(kit.store, message="sync: app") == 0
    subjects = git(kit.store, "log", "--format=%s").splitlines()
    assert subjects == ["sync: app", "theirs", "the project's notes"]
    assert git(kit.origin, "rev-parse", "app") == heads(kit.store)
    assert git(kit.origin, "rev-parse", "main") == main
    files = git(kit.store, "ls-files").split()
    assert "scratch/probe.txt" not in files and "AGENTS.md" not in files
    assert (kit.store / ".gitignore").read_bytes() == b"scratch/\n", "the branch's rules are the project's own"


def test_a_rebase_that_conflicts_is_undone_and_nothing_is_committed(kit):
    put(kit.store, "notes.md", "mine\n")
    git(kit.store, "commit", "-q", "-am", "mine")
    put(kit.store, "other.md", "not committed\n")
    before = heads(kit.store)
    kit.move_origin()
    log = Logger()
    assert sync_agents(kit.store, message="sync: app", logger=log) != 0
    assert_as_it_was(kit.store, before)
    assert (kit.store / "notes.md").read_bytes() == b"mine\n"
    assert (kit.store / "other.md").read_bytes() == b"not committed\n"
    assert "origin/app" in log.text and "pull --rebase origin app" in log.text


def test_uncommitted_work_that_conflicts_with_the_pull_is_put_back(kit):
    put(kit.store, "notes.md", "not committed\n")
    before = heads(kit.store)
    kit.move_origin()
    assert sync_agents(kit.store, message="sync: app") != 0
    assert_as_it_was(kit.store, before)
    assert (kit.store / "notes.md").read_bytes() == b"not committed\n"
    assert not (kit.store / "theirs.md").exists()


def test_a_fetch_head_another_sync_wrote_is_not_used(kit, monkeypatch):
    kit.move_origin()
    theirs = git(kit.origin, "rev-parse", "app")
    run = _link._git

    def and_another_fetches(target, *args, **kwargs):
        done = run(target, *args, **kwargs)
        if args[0] == "fetch":
            head = git(kit.store, "rev-parse", "--path-format=absolute", "--git-path", "FETCH_HEAD")
            assert not Path(head).exists(), "the pull goes through the file every fetch writes"
        return done

    monkeypatch.setattr(_link, "_git", and_another_fetches)
    assert sync_agents(kit.store, message="sync: app") == 0
    assert git(kit.store, "merge-base", "--is-ancestor", theirs, "HEAD") == ""


def test_a_pull_that_fails_for_another_reason_says_gits_own(kit):
    put(kit.store, "notes.md", "not committed\n")
    before = heads(kit.store)
    kit.move_origin()
    lock = Path(git(kit.store, "rev-parse", "--path-format=absolute", "--git-path", "index.lock"))
    lock.write_bytes(b"")
    log = Logger()
    try:
        assert sync_agents(kit.store, message="sync: app", logger=log) != 0
    finally:
        lock.unlink()
    assert_as_it_was(kit.store, before)
    assert "sync again" in log.text and "could not be rebased" not in log.text
    assert "lock" in log.text or "stash" in log.text


def test_a_push_that_raced_and_cannot_be_rebased_leaves_no_rebase(kit):
    put(kit.store, "notes.md", "mine\n")
    kit.move_origin()
    assert sync_agents(kit.store, message="sync: app", pull=False) != 0  # the push is rejected, then rebased
    assert git(kit.store, "symbolic-ref", "--short", "HEAD") == "app"
    assert git(kit.store, "status", "--porcelain") == ""
    assert (kit.store / "notes.md").read_bytes() == b"mine\n"


def test_a_rebase_somebody_left_in_progress_is_not_committed_on(kit):
    put(kit.store, "notes.md", "mine\n")
    git(kit.store, "commit", "-q", "-am", "mine")
    kit.move_origin()
    git(kit.store, "pull", "-q", "--rebase", "origin", "app", ok=False)
    before = heads(kit.store)
    log = Logger()
    assert sync_agents(kit.store, message="sync: app", logger=log) != 0
    assert heads(kit.store) == before and "rebase" in log.text
    assert "UU notes.md" in git(kit.store, "status", "--porcelain")


def cut_off_rebase(store, age=3600):
    """What git leaves when it is killed right after it set the uncommitted work aside."""
    commit = git(store, "stash", "create")
    state = store / git(store, "rev-parse", "--git-path", "rebase-merge")
    state.mkdir()
    (state / "autostash").write_bytes(commit.encode() + b"\n")
    os.utime(state, (time.time() - age,) * 2)
    return state


@pytest.mark.parametrize("in_folder", [None, "mine\n", "newer\n"], ids=["reset", "untouched", "changed"])
def test_a_rebase_cut_off_as_it_started_is_cleared_and_its_work_kept(kit, in_folder):
    put(kit.store, "notes.md", "mine\n")
    state = cut_off_rebase(kit.store)
    git(kit.store, "checkout", "-q", "--", "notes.md")
    if in_folder:
        put(kit.store, "notes.md", in_folder)
    log = Logger()
    assert sync_agents(kit.store, message="sync: app", logger=log) == 0, log.text
    assert not state.exists()
    assert git(kit.store, "show", "origin/app:notes.md") == (in_folder or "mine\n").strip()
    stashed = git(kit.store, "stash", "list")
    assert ("stash list" in log.text and stashed) if in_folder == "newer\n" else stashed == ""


def test_a_rebase_that_may_just_be_starting_is_left_alone(kit):
    put(kit.store, "notes.md", "mine\n")
    state = cut_off_rebase(kit.store, age=0)
    _link._clear_cut_off_rebase(kit.store, Logger().info)
    assert (state / "autostash").is_file()


def test_a_detached_head_is_not_pulled_and_that_is_said(kit):
    kit.move_origin()
    git(kit.store, "checkout", "-q", "--detach")
    log = Logger()
    assert sync_agents(kit.store, message="sync: app", logger=log) == 0
    assert "detached HEAD" in log.text
    assert not (kit.store / "theirs.md").exists() and not (kit.store / "AGENTS.md").exists()


def test_a_branch_the_remote_does_not_have_is_not_pulled_and_that_is_said(kit):
    git(kit.store, "checkout", "-q", "-b", "fresh")
    put(kit.store, "mine.md")
    log = Logger()
    assert sync_agents(kit.store, message="sync: fresh", logger=log) == 0
    assert "origin has no branch fresh" in log.text
    assert git(kit.origin, "rev-parse", "fresh") == heads(kit.store)
    assert git(kit.store, "log", "--format=%s").splitlines() == ["sync: fresh", "the project's notes"]


def test_a_branch_with_an_upstream_of_another_name_uses_it(kit):
    git(kit.store, "branch", "-q", "-m", "app", "local-name")
    kit.move_origin()
    put(kit.store, "mine.md")
    assert sync_agents(kit.store, message="sync") == 0
    assert (kit.store / "theirs.md").is_file()
    assert git(kit.origin, "rev-parse", "app") == heads(kit.store)
    assert git(kit.origin, "branch", "--list", "local-name") == ""


def test_the_session_start_pull_is_undone_too(kit):
    put(kit.store, "notes.md", "mine\n")
    git(kit.store, "commit", "-q", "-am", "mine")
    before = heads(kit.store)
    kit.move_origin()
    log = Logger()
    assert _link.pull_store(kit.store, logger=log) != 0
    assert_as_it_was(kit.store, before)
    start = (ROOT / "hooks" / "private-sync-start.sh").read_text(encoding="utf-8")
    assert 'run_link.py" pull' in start and "pull --rebase" not in start


def start_hook(kit, project, python):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENTS_", "DOTAGENTS_"))}
    env.update(AGENTS_HOME=str(kit.agents), CLAUDE_PROJECT_DIR=str(project), AGENTS_PYTHON=python,
               AOS_HOOK_EVENT="session-start", PRIVATE_SYNC_MAINTENANCE_INTERVAL="0")
    return subprocess.run([SH, (ROOT / "hooks" / "private-sync-start.sh").as_posix()], env=env, text=True,
                          capture_output=True, stdin=subprocess.DEVNULL, cwd=str(project), timeout=300)


@pytest.mark.skipif(SH is None, reason="the hook scripts are POSIX shell")
def test_the_start_hook_links_from_the_local_copy_when_the_pull_conflicts(kit):
    put(kit.agents, "AGENTS.md", "theirs\n")
    git(kit.agents, "commit", "-q", "-am", "theirs")
    git(kit.agents, "push", "-q", "origin", "main")
    git(kit.agents, "reset", "-q", "--hard", "HEAD^")
    put(kit.agents, "AGENTS.md", "mine\n")
    git(kit.agents, "commit", "-q", "-am", "mine")
    before = heads(kit.agents)
    project = kit.agents.parent / "lib"
    project.mkdir()
    done = start_hook(kit, project, sys.executable)
    assert done.returncode == 0 and done.stdout == "", done.stderr
    assert "could not be rebased onto origin/main" in done.stderr
    assert "pull failed, using the local copy" in done.stderr
    assert git(project / ".agents", "symbolic-ref", "--short", "HEAD") == "lib"
    assert git(kit.agents, "symbolic-ref", "--short", "HEAD") == "main" and heads(kit.agents) == before


@pytest.mark.skipif(SH is None, reason="the hook scripts are POSIX shell")
def test_the_start_hook_does_not_fail_the_session_without_python(kit):
    done = start_hook(kit, kit.project, str(kit.agents / "no-such-python"))
    assert done.returncode == 0 and done.stdout == ""
    assert "pull failed, using the local copy" in done.stderr and "link failed" in done.stderr
