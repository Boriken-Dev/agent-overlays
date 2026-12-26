"""`records audit`: every class of problem, against a repository built in the test."""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("duho")

from closing_env import commit, git, project
from tools_env import no_machine_agent_files  # noqa: F401

OVERLAY = Path(__file__).resolve().parents[1]

import _audit

RECORDS = OVERLAY / "skills" / "records" / "records.py"
SINCE = datetime.date(2026, 1, 1)


def record(repo, rel, meta="", body="text\n", day="2026-02-01"):
    path = Path(repo, ".agents", rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\nclosed: %s\n%s---\n\n%s" % (day, meta, body), encoding="utf-8")
    return path


def kinds(problems):
    return sorted({p.kind for p in problems})


def run(repo, **kwargs):
    return _audit.audit([repo], SINCE, **kwargs)


def test_a_record_with_a_pushed_commit_is_clean(tmp_path):
    repo, sha = project(tmp_path)
    record(repo, "findings/processed/ok.md", "commits: [%s]\n" % sha)
    assert run(repo) == []


def test_a_commit_off_main_is_reported_and_a_rebased_one_is_not(tmp_path):
    repo, _ = project(tmp_path)
    git(repo, "switch", "-q", "-c", "side")
    rebased = commit(repo, "one", "feat: landed under another id")
    lost = commit(repo, "two", "feat: never landed")
    git(repo, "switch", "-q", "main")
    commit(repo, "one", "feat: landed under another id")
    git(repo, "push", "-q", "origin", "main")
    record(repo, "findings/processed/a.md", body="## Resolution (2026-02-01)\n\ncommit %s\n" % rebased[:10])
    record(repo, "findings/processed/b.md", body="## Resolution (2026-02-01)\n\ncommit %s\n" % lost[:10])
    found = run(repo)
    assert [(p.kind, p.where) for p in found] == [("off-main", "findings/processed/b.md")]


def test_no_evidence_and_owner_quote_and_old_records(tmp_path):
    repo, _ = project(tmp_path)
    record(repo, "findings/processed/bare.md", body="## Resolution (2026-02-01)\n\nnot a defect\n")
    record(repo, "findings/processed/said.md", 'owner_quote: "drop it"\n')
    record(repo, "findings/processed/old.md", day="2025-06-01")
    assert [(p.kind, p.where) for p in run(repo)] == [("no-evidence", "findings/processed/bare.md")]


def test_a_missing_move_target_is_reported_and_a_moved_one_is_found(tmp_path):
    repo, _ = project(tmp_path)
    record(repo, "findings/processed/target.md", 'owner_quote: "yes"\n')
    record(repo, "findings/processed/good.md", "moved_to: .agents/findings/active/target.md\n")
    record(repo, "findings/processed/bad.md", body="## Resolution (2026-02-01)\n\nMoved to proj:nothing-here.\n")
    assert [(p.kind, p.where) for p in run(repo)] == [("missing-target", "findings/processed/bad.md")]


def test_a_done_plan_with_open_boxes(tmp_path):
    repo, sha = project(tmp_path)
    body = "# P\n\n## Progress\n\n- [x] Phase 1: a\n- [ ] Phase 2: b\n"
    record(repo, "plans/completed/p.md", "commits: [%s]\n" % sha, body)
    assert kinds(run(repo)) == ["unticked"]


def test_no_remote_and_stale_files(tmp_path):
    bare = tmp_path / "lonely"
    subprocess.run(["git", "init", "-q", "-b", "main", str(bare)], check=True)
    (bare / "new.txt").write_text("x", encoding="utf-8")
    (bare / ".agents" / "findings").mkdir(parents=True)
    assert kinds(run(bare)) == ["no-remote"]
    old = time.time() - 2 * _audit.STALE_SECONDS
    os.utime(bare / "new.txt", (old, old))
    assert kinds(run(bare)) == ["no-remote", "stale"]


def test_a_decision_without_the_owner_is_a_warning(tmp_path):
    repo, _ = project(tmp_path)
    (repo / ".agents" / "findings").mkdir()
    (repo / "decisions.md").write_text(
        "# Decisions\n\n## One\n\nStatus: adopted\n\n## Two\n\nStatus: adopted (owner, 2026-01-02)\n\n"
        "## Three\n\nStatus: proposed\n", encoding="utf-8")
    git(repo, "add", "decisions.md")
    git(repo, "commit", "-q", "-m", "docs: decisions")
    record(repo, "decisions/decided/D01_x.md")
    found = run(repo)
    assert [p.kind for p in found] == ["warning", "warning"]
    assert "'One'" in found[0].detail


def test_no_record_folders_is_said_and_strict_fails(tmp_path):
    repo, _ = project(tmp_path)
    assert [p.line() for p in run(repo)] == ["NO RECORDS at %s: nothing was checked" % repo.resolve()]

    def cli(*args):
        env = dict(os.environ, ENGINEERING_OVERLAY_ROOT=str(OVERLAY))
        return subprocess.run([sys.executable, str(RECORDS), "audit", str(repo), "--since", "2026-01-01", *args],
                              capture_output=True, text=True, env=env)

    plain, strict = cli(), cli("--strict")
    assert plain.returncode == 0 and "NO RECORDS at" in plain.stdout and "0 " not in plain.stdout
    assert strict.returncode == 1 and "NO RECORDS at" in strict.stdout


def test_a_family_shares_one_repositorys_store(tmp_path):
    holder, held = project(tmp_path, "holder")
    member, _ = project(tmp_path, "member")
    git(member, "switch", "-q", "-c", "work")
    mine = commit(member, "member-work")
    git(member, "switch", "-q", "main")
    git(member, "merge", "-q", "--ff-only", "work")
    git(member, "push", "-q", "origin", "main")
    record(holder, "findings/processed/a.md", "commits: [%s]\n" % mine)
    record(holder, "findings/processed/b.md", "commits: [%s]\n" % held)
    assert _audit.audit([holder, member], SINCE, stores={member: holder}) == []
    assert _audit.audit([member], SINCE, stores={member: holder}) == []
    (member / ".agents" / "records.toml").write_text('[audit]\nstore = "../holder"\n', encoding="utf-8")
    assert _audit.audit([member], SINCE) == []
