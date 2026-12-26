"""Closing a plan or a record is refused without evidence: a commit on origin, the owner's words, or a moved-to."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("duho")

from closing_env import commit, git, project
from tools_env import no_machine_agent_files  # noqa: F401

OVERLAY = Path(__file__).resolve().parents[1]

import _closing
import _plans
from _records import parse_frontmatter

PLANS = OVERLAY / "skills" / "plans" / "plans.py"
RECORDS = OVERLAY / "skills" / "records" / "records.py"
OWNER = ("--owner", "leave it: \"not worth it\"", "--date", "2026-01-02")


def cli(script, repo, *args):
    env = dict(os.environ, ENGINEERING_OVERLAY_ROOT=str(OVERLAY), AGENTS_PROJECT_ROOT=str(repo),
               AGENTS_SCOPE_PIN="1")
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, cwd=str(repo), env=env)


def new_plan(repo, name="thing", *, check=True, body=""):
    store = _plans.PlansStore(repo / ".agents" / "plans")
    store.add(name, phases=["only"])
    if body:
        store.edit_body(name, section="facts", append=body)
    store.set_status(name, "executing")
    if check:
        plan = store.require(name)
        plan.mark("1", "x", "did it")
        store.save(plan)
    return store


def meta_of(path):
    return parse_frontmatter(path.read_text(encoding="utf-8"), typed=True)[0]


def test_done_without_evidence_is_refused_and_points_at_review(tmp_path):
    repo, _ = project(tmp_path)
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "looks fine")
    assert done.returncode != 0
    assert "--commit" in done.stderr and "plans status thing review" in done.stderr
    assert (repo / ".agents" / "plans" / "executing" / "thing.md").is_file()


def test_done_with_a_pushed_commit_records_it(tmp_path):
    repo, sha = project(tmp_path)
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "built", "--commit", sha[:10])
    assert done.returncode == 0, done.stderr
    closed = repo / ".agents" / "plans" / "completed" / "thing.md"
    meta = meta_of(closed)
    assert meta["commits"] == [sha]
    assert sha[:10] in meta["outcome"]
    assert "## Resolution (" in closed.read_text(encoding="utf-8")
    reopened = _plans.PlansStore(repo / ".agents" / "plans").set_status("thing", "ready")
    assert "commits" not in reopened.meta


@pytest.mark.parametrize("given", ["main", "origin/main", "HEAD", "0123456789abcdef0123456789abcdef01234567"])
def test_a_name_or_an_unknown_id_is_not_a_commit(tmp_path, given):
    repo, _ = project(tmp_path)
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", given)
    assert done.returncode != 0 and "commit" in done.stderr


def test_a_commit_only_on_a_branch_is_refused(tmp_path):
    repo, _ = project(tmp_path)
    git(repo, "switch", "-q", "-c", "side")
    sha = commit(repo, "side-work")
    git(repo, "push", "-q", "-u", "origin", "side")
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", sha)
    assert done.returncode != 0 and "not on origin/main" in done.stderr


def test_a_failed_fetch_refuses_unless_offline(tmp_path):
    repo, sha = project(tmp_path)
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", sha)
    assert done.returncode != 0 and "--offline" in done.stderr
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", sha, "--offline")
    assert done.returncode == 0, done.stderr
    assert meta_of(repo / ".agents" / "plans" / "completed" / "thing.md")["offline"] is True


def test_open_boxes_need_the_owner_and_force_alone_is_refused(tmp_path):
    repo, sha = project(tmp_path)
    new_plan(repo, check=False)
    for extra, message in ((("--commit", sha), "not finished"), (("--commit", sha, "--force"), "--force needs")):
        done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", *extra)
        assert done.returncode != 0 and message in done.stderr
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "declined", *OWNER)
    assert done.returncode == 0, done.stderr
    meta = meta_of(repo / ".agents" / "plans" / "completed" / "thing.md")
    assert meta["owner_quote"] == OWNER[1] and str(meta["owner_date"]) == "2026-01-02"


def test_owner_needs_a_date(tmp_path):
    repo, _ = project(tmp_path)
    new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--owner", "drop it")
    assert done.returncode != 0 and "--date" in done.stderr


def test_a_named_platform_needs_verified(tmp_path):
    repo, sha = project(tmp_path)
    new_plan(repo, body="- Done-when: it runs on Android and in CI")
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", sha)
    assert done.returncode != 0 and "Android, CI" in done.stderr
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--commit", sha, "--verified", "Waydroid, CI run 12")
    assert done.returncode == 0, done.stderr


def test_moved_to_must_exist_and_be_open_or_done(tmp_path):
    repo, _ = project(tmp_path)
    store = new_plan(repo)
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--moved-to", "nowhere.md")
    assert done.returncode != 0 and "no such record" in done.stderr
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--moved-to",
               str(store.require("thing").path))
    assert done.returncode != 0 and "being closed" in done.stderr
    store.add("successor", phases=["one"])
    done = cli(PLANS, repo, "status", "thing", "done", "-m", "x", "--moved-to", "proj:successor")
    assert done.returncode == 0, done.stderr
    assert meta_of(repo / ".agents" / "plans" / "completed" / "thing.md")["moved_to"] == "proj:successor"


def test_set_and_add_cannot_close_a_plan(tmp_path):
    repo, _ = project(tmp_path)
    new_plan(repo)
    done = cli(PLANS, repo, "set", "thing", "--attr", "status=done")
    assert done.returncode != 0 and "needs evidence" in done.stderr
    done = cli(PLANS, repo, "add", "other", "--status", "done")
    assert done.returncode != 0 and "not created done" in done.stderr


@pytest.fixture
def finding(tmp_path):
    repo, sha = project(tmp_path)
    folder = repo / ".agents" / "findings" / "active"
    folder.mkdir(parents=True)
    (folder / "slow.md").write_text("---\ndescription: it is slow\n---\n\nit is slow\n", encoding="utf-8")
    return repo, sha


def test_records_mv_and_set_refuse_a_close_without_evidence(finding):
    repo, _ = finding
    done = cli(RECORDS, repo, "mv", "findings", "slow", "processed")
    assert done.returncode != 0 and "needs evidence" in done.stderr
    for args in (("set", "findings", "slow", "--attr", "status=processed"),
                 ("mv", "findings", "slow", "./processed"),
                 ("add", "findings", "new", "--status", "processed")):
        done = cli(RECORDS, repo, *args)
        assert done.returncode != 0, args
    assert (repo / ".agents" / "findings" / "active" / "slow.md").is_file()


def test_records_mv_with_a_commit_moves_and_records_it(finding):
    repo, sha = finding
    done = cli(RECORDS, repo, "mv", "findings", "slow", "processed", "--commit", sha, "-m", "made it fast")
    assert done.returncode == 0, done.stderr
    moved = repo / ".agents" / "findings" / "processed" / "slow.md"
    text = moved.read_text(encoding="utf-8")
    assert meta_of(moved)["commits"] == [sha]
    assert "made it fast" in text and "- commit " + sha in text


def test_records_mv_on_plans_applies_the_plan_rules(tmp_path):
    repo, sha = project(tmp_path)
    new_plan(repo, check=False)
    done = cli(RECORDS, repo, "mv", "plans", "thing", "done", "--commit", sha, "-m", "x")
    assert done.returncode != 0 and "not finished" in done.stderr
    done = cli(RECORDS, repo, "mv", "plans", "thing", "done", "-m", "x", *OWNER)
    assert done.returncode == 0, done.stderr
    assert (repo / ".agents" / "plans" / "completed" / "thing.md").is_file()


def test_places_named_ignores_earlier_resolutions():
    assert _closing.places_named("works\n\n## Resolution (2026-01-01)\n\nran on Windows\n") == []
    assert _closing.places_named("the live server and macOS") == ["macOS", "a live service"]
