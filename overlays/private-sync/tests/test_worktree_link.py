"""A linked git worktree of a project uses the main checkout's ``.agents``: it is given a link to it,
never a store branch of its own, and removing the worktree leaves the notes alone."""
import os
import shutil
import subprocess

import pytest

import _link
from _link import link_project, sync_agents
from storekit import GIT_ENV, Logger, git, put


def branches(kit):
    return set(git(kit.agents, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def is_the_main_store(kit):
    link = kit.worktree / ".agents"
    return link.exists() and os.path.samefile(str(link), str(kit.store))


@pytest.fixture(params=["symlink", "junction"])
def kind(request, monkeypatch):
    """The link kinds: a symlink, and what Windows gets when it refuses one."""
    if request.param == "junction":
        if os.name != "nt":
            pytest.skip("junctions are Windows'")

        def refused(*a, **k):
            raise OSError("a required privilege is not held by the client")

        monkeypatch.setattr(_link.os, "symlink", refused)
    return request.param


def test_a_linked_worktree_is_linked_to_the_main_checkouts_store(kit, kind):
    log = Logger()
    link_project(kit.worktree, kit.agents, logger=log)
    assert is_the_main_store(kit), log.text
    assert os.path.islink(str(kit.worktree / ".agents")) == (kind == "symlink")
    assert (kit.worktree / ".agents" / "notes.md").read_bytes() == b"base\n"
    assert branches(kit) == {"main", "app"}
    link_project(kit.worktree, kit.agents, logger=log)
    assert is_the_main_store(kit) and "linked (already)" in log.text


def test_an_empty_agents_folder_is_replaced_by_the_link(kit):
    (kit.worktree / ".agents" / "plans").mkdir(parents=True)
    link_project(kit.worktree, kit.agents)
    assert is_the_main_store(kit)


def test_what_is_written_in_the_worktree_syncs_on_the_projects_branch(kit, kind):
    link_project(kit.worktree, kit.agents)
    put(kit.worktree / ".agents", "found.md")
    assert sync_agents(kit.agents, project_dir=kit.worktree, message="sync: wt", main=False) == 0
    assert "found.md" in git(kit.origin, "ls-tree", "-r", "--name-only", "app")
    assert branches(kit) == {"main", "app"}


def test_without_a_store_in_the_main_checkout_it_is_left_alone(kit):
    os.rename(str(kit.store), str(kit.project / "moved-away"))
    log = Logger()
    link_project(kit.worktree, kit.agents, logger=log)
    assert not os.path.lexists(str(kit.worktree / ".agents"))
    assert branches(kit) == {"main", "app"} and "--name" in log.text


def test_an_agents_folder_with_content_is_left_alone_by_link_and_by_sync(kit):
    mine = put(kit.worktree, ".agents/mine.md", "mine\n")
    link_project(kit.worktree, kit.agents)
    sync_agents(kit.agents, project_dir=kit.worktree, message="sync: wt", main=False)
    assert mine.read_bytes() == b"mine\n" and not is_the_main_store(kit)
    assert branches(kit) == {"main", "app"}
    assert not (kit.agents / "projects").exists(), "sync does not make a store for it either"


def test_a_name_given_by_the_user_makes_a_branch_and_that_worktree_is_then_left_alone(kit):
    link_project(kit.worktree, kit.agents, name="topic-notes")
    store = kit.worktree / ".agents"
    assert git(store, "symbolic-ref", "--short", "HEAD") == "topic-notes"
    link_project(kit.worktree, kit.agents)
    assert git(store, "symbolic-ref", "--short", "HEAD") == "topic-notes" and not is_the_main_store(kit)


@pytest.mark.parametrize("layout", ["branch", "dir"])
def test_giving_a_linked_worktree_a_store_of_its_own_does_not_take_the_main_checkouts_notes(kit, kind, layout, monkeypatch):
    if layout == "dir":  # the main checkout's .agents is itself a link, to a folder that is no checkout
        notes = put(kit.agents, "projects/app/notes.md", "base\n").parent
        os.rename(str(kit.store), str(kit.project / "moved-away"))
        assert _link._make_link(notes, kit.store)
    link_project(kit.worktree, kit.agents)
    assert is_the_main_store(kit)
    link_project(kit.worktree, kit.agents, name="topic-notes", force=True)
    assert (kit.store / "notes.md").read_bytes() == b"base\n"
    assert git(kit.worktree / ".agents", "symbolic-ref", "--short", "HEAD") == "topic-notes"
    assert not (kit.worktree / ".agents" / "notes.md").exists()


def test_removing_the_worktree_never_deletes_the_main_checkouts_notes(kit, kind):
    def notes_are_whole():
        return all((kit.store / name).is_file() for name in (".git", ".gitignore", "notes.md", "other.md"))

    link = kit.worktree / ".agents"
    link_project(kit.worktree, kit.agents)
    git(kit.worktree, "clean", "-ffdxq")
    assert notes_are_whole() and not os.path.lexists(str(link))

    link_project(kit.worktree, kit.agents)
    assert is_the_main_store(kit)
    git(kit.project, "worktree", "remove", "--force", str(kit.worktree))
    assert notes_are_whole()
    # git leaves a junction, and so the folder around it, behind; it removes a symlink.
    assert os.path.lexists(str(link)) == (kind == "junction")
    if kit.worktree.exists():
        assert os.listdir(str(kit.worktree)) == [".agents"]
        shutil.rmtree(str(kit.worktree))
        assert notes_are_whole() and not kit.worktree.exists()


def test_a_path_outside_ascii_is_read_whole(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    main = tmp_path / "\u00c1rtico"
    subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
    git(main, "commit", "-q", "--allow-empty", "-m", "first")
    git(main, "worktree", "add", "-q", "-b", "topic", str(tmp_path / "wt"))
    linked, found = _link._linked_worktree(tmp_path / "wt")
    assert linked and found is not None and os.path.samefile(str(found), str(main))
    assert _link._linked_worktree(main) == (False, None)
