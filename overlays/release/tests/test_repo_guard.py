"""repo-guard: commit and push under one identity with no agent attribution, deps in step, CI once.

Every test runs on a temporary repository with a local bare remote; `leak-check` is a stand-in script that prints
the verdict the test asks for, and the host of `ci` is a fake."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

OVERLAY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OVERLAY.parent / "engineering" / "lib" / "python"))
_spec = importlib.util.spec_from_file_location("repo_guard", OVERLAY / "bin" / "repo_guard.py")
guard = importlib.util.module_from_spec(_spec)
sys.modules["repo_guard"] = guard
_spec.loader.exec_module(guard)

NAME, EMAIL = "Guard Tester", "guard@example.test"
PLAIN = ["-c", "user.name=Someone Else", "-c", "user.email=else@example.test", "-c", "commit.gpgsign=false"]


def git(cwd, *args, check=True):
    done = subprocess.run(["git", "-C", str(cwd), "-c", "core.autocrlf=false", *args], capture_output=True, text=True)
    if check and done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.strip()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A bare remote, a working clone with one pushed commit, the machine file, and a leak-check stand-in."""
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True, capture_output=True)
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    git(work, "checkout", "-q", "-B", "main")
    git(work, "add", "-A")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "commit", "-q", "-m", "chore: start")
    git(work, "push", "-q", "origin", "main")
    local = tmp_path / "local.toml"
    local.write_text(f'[identity]\nname = "{NAME}"\nemail = "{EMAIL}"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_TOOLS_LOCAL", str(local))
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    stub = stubs / "skills" / "leak-check" / "leak_check.py"
    stub.parent.mkdir(parents=True)
    stub.write_text(
        "import os, sys\nverdict = os.environ['LEAK_VERDICT']\nprint(verdict)\n"
        "sys.exit(0 if verdict.startswith('PASS') else 1)\n", encoding="utf-8")
    monkeypatch.setenv("ENGINEERING_OVERLAY_ROOT", str(stubs))
    monkeypatch.setenv("LEAK_VERDICT", "PASS")
    return work, bare


def project_file(work, text):
    (work / ".agents").mkdir(exist_ok=True)
    (work / ".agents" / "agent-tools.toml").write_text(text, encoding="utf-8")


def commit_file(work, name, message, *, plain=False):
    (work / name).write_text(name + "\n", encoding="utf-8")
    git(work, "add", name)
    identity = PLAIN if plain else ["-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false"]
    git(work, *identity, "commit", "-q", "-m", message)
    return git(work, "rev-parse", "HEAD")


def remote_main(bare):
    return git(bare, "rev-parse", "main")


def main(*argv):
    return guard.main([str(a) for a in argv])


def test_commit_uses_the_identity(world, capsys):
    work, _ = world
    (work / "b.txt").write_text("b\n", encoding="utf-8")
    git(work, "add", "b.txt")
    assert main("commit", "-C", work, "-m", "feat: b\n\nCo-authored-by: Jane Doe <jane@example.test>") == 0
    assert git(work, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == f"{NAME} <{EMAIL}>|{NAME} <{EMAIL}>"


def test_commit_uses_the_identity_over_the_author_variables(world, monkeypatch):
    work, _ = world
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "Someone Else")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "else@example.test")
    (work / "b.txt").write_text("b\n", encoding="utf-8")
    git(work, "add", "b.txt")
    assert main("commit", "-C", work, "-m", "feat: b") == 0
    assert git(work, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == f"{NAME} <{EMAIL}>|{NAME} <{EMAIL}>"


@pytest.mark.parametrize("trailer", [
    "Claude-Session: https://claude.ai/code/session_01",
    "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>",
    "Generated with [Claude Code](https://claude.com/claude-code)",
])
def test_commit_refuses_attribution(world, capsys, trailer):
    work, _ = world
    (work / "b.txt").write_text("b\n", encoding="utf-8")
    git(work, "add", "b.txt")
    before = git(work, "rev-parse", "HEAD")
    assert main("commit", "-C", work, "-m", f"feat: b\n\n{trailer}") == 1
    assert "refused: agent attribution in the commit message" in capsys.readouterr().err
    assert git(work, "rev-parse", "HEAD") == before


def test_commit_without_an_identity_names_the_file_and_key(world, capsys, monkeypatch, tmp_path):
    work, _ = world
    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("AGENT_TOOLS_LOCAL", str(empty))
    assert main("commit", "-C", work, "-m", "x") == 2
    err = capsys.readouterr().err
    assert "empty.toml" in err and "[identity] name is required" in err


def test_push_publishes_and_fast_forwards_the_checkout(world, tmp_path, capsys):
    work, bare = world
    mirror = tmp_path / "mirror"
    subprocess.run(["git", "clone", "-q", str(bare), str(mirror)], check=True, capture_output=True)
    git(mirror, "checkout", "-q", "main")
    project_file(work, f'[repo_guard]\ncheckout = "{mirror.as_posix()}"\n')
    tip = commit_file(work, "b.txt", "feat: b")
    assert main("push", "-C", work) == 0
    assert remote_main(bare) == tip
    assert git(mirror, "rev-parse", "HEAD") == tip
    out = capsys.readouterr().out
    assert "PASS" in out and "checkout:" in out


def test_push_with_nothing_to_push_still_checks(world, capsys):
    work, bare = world
    before = remote_main(bare)
    assert main("push", "-C", work) == 0
    assert "nothing to push" in capsys.readouterr().out
    assert remote_main(bare) == before


def test_push_refuses_a_commit_by_another_identity_naming_it(world, capsys):
    work, bare = world
    before = remote_main(bare)
    bad = commit_file(work, "b.txt", "feat: b", plain=True)
    assert main("push", "-C", work) == 1
    err = capsys.readouterr().err
    assert bad[:10] in err and "Someone Else" in err
    assert remote_main(bare) == before


def test_push_refuses_a_session_trailer_naming_the_commit(world, capsys):
    work, bare = world
    before = remote_main(bare)
    bad = commit_file(work, "b.txt", "feat: b\n\nClaude-Session: https://claude.ai/code/session_01")
    assert main("push", "-C", work) == 1
    err = capsys.readouterr().err
    assert f"commit {bad[:10]}" in err and "a *-Session: trailer" in err
    assert remote_main(bare) == before


def test_push_allows_a_human_co_author(world):
    work, bare = world
    tip = commit_file(work, "b.txt", "feat: b\n\nCo-authored-by: Jane Doe <jane@example.test>")
    assert main("push", "-C", work) == 0
    assert remote_main(bare) == tip


def test_push_refuses_a_branch_that_is_not_a_fast_forward(world, tmp_path, capsys):
    work, bare = world
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True, capture_output=True)
    git(other, "checkout", "-q", "main")
    (other / "x.txt").write_text("x\n", encoding="utf-8")
    git(other, "add", "x.txt")
    git(other, *PLAIN, "commit", "-q", "-m", "other")
    git(other, "push", "-q", "origin", "main")
    commit_file(work, "b.txt", "feat: b")
    assert main("push", "-C", work) == 1
    assert "not a fast-forward" in capsys.readouterr().err


def test_push_refuses_uncommitted_changes(world, capsys):
    work, _ = world
    (work / "a.txt").write_text("changed\n", encoding="utf-8")
    assert main("push", "-C", work) == 1
    assert "uncommitted changes" in capsys.readouterr().err


def test_push_refuses_when_leak_check_fails(world, capsys, monkeypatch):
    work, bare = world
    before = remote_main(bare)
    commit_file(work, "b.txt", "feat: b")
    monkeypatch.setenv("LEAK_VERDICT", "FAIL (1 hits)")
    assert main("push", "-C", work) == 1
    assert "leak-check: FAIL (1 hits)" in capsys.readouterr().err
    assert remote_main(bare) == before


def test_push_refuses_when_the_scan_flags_a_binary(world, capsys):
    work, bare = world
    before = remote_main(bare)
    (work / "tool.exe").write_bytes(b"MZ\x90\x00" + bytes(range(256)) * 8)
    git(work, "add", "tool.exe")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: exe")
    assert main("push", "-C", work) == 1
    assert "scan: FAIL" in capsys.readouterr().err
    assert remote_main(bare) == before


def test_push_runs_pre_push_commands(world, capsys):
    work, bare = world
    before = remote_main(bare)
    project_file(work, f'[repo_guard]\npre_push = [["{Path(sys.executable).as_posix()}", "-c", "raise SystemExit(3)"]]\n')
    commit_file(work, "b.txt", "feat: b")
    assert main("push", "-C", work) == 1
    assert "failed (3)" in capsys.readouterr().err
    assert remote_main(bare) == before


def test_push_to_another_branch_and_remote_name(world, tmp_path):
    work, bare = world
    git(work, "remote", "rename", "origin", "upstream")
    git(work, "checkout", "-q", "-B", "trunk")
    git(work, "push", "-q", "upstream", "trunk")
    project_file(work, '[repo_guard]\nmain = "trunk"\nremote = "upstream"\n')
    tip = commit_file(work, "b.txt", "feat: b")
    assert main("push", "-C", work) == 0
    assert git(bare, "rev-parse", "trunk") == tip


# --- deps ---------------------------------------------------------------------------------------------------

BUILD_STUB = '''\
import os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
root = Path(args[args.index("--root") + 1])
rest = args[args.index("--root") + 2:]
deps = root.parent / "deps-checkout"
def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=stub", "-c", "user.email=stub@example.test",
                           "-c", "commit.gpgsign=false", *a], check=True, capture_output=True, text=True).stdout.strip()
if rest[:2] == ["deps", "path"]:
    print(deps)
elif rest[:2] == ["deps", "check"]:
    held = deps / "crates.txt"
    sys.exit(0 if held.is_file() and held.read_text() == Path(root, "Cargo.lock").read_text() else 1)
elif rest[:2] == ["deps", "refresh"]:
    if os.environ.get("REFRESH_FAILS"):
        sys.exit("deps-checkout is not on a branch")
    git(deps, "checkout", "-q", "-B", "deps")
    (deps / "crates.txt").write_text(Path(root, "Cargo.lock").read_text())
    git(deps, "add", "-A")
    git(deps, "commit", "-q", "-m", "chore: crates")
    Path(root, "pin.txt").write_text(git(deps, "rev-parse", "HEAD"))
    git(root, "add", "pin.txt")
    git(root, "commit", "-q", "-m", "chore: pin")
    print("pinned deps")
elif rest[0] == "scan":
    print("PASS: 0 flagged, 1 paths scanned")
'''


def deps_world(world, tmp_path):
    work, bare = world
    stub = work / "tools"
    stub.mkdir(exist_ok=True)
    (stub / "build.py").write_text(BUILD_STUB, encoding="utf-8")
    (stub / "build.cfg").write_text('[deps]\ncargo_lock = "Cargo.lock"\n', encoding="utf-8")
    (work / "Cargo.lock").write_text("v1\n", encoding="utf-8")
    project_file(work, '[repo_guard]\nlog = "deps_refreshes.md"\n')
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "chore: tools")
    git(work, "push", "-q", "origin", "main")
    checkout = tmp_path / "deps-checkout"
    subprocess.run(["git", "init", "-q", "-b", "deps", str(checkout)], check=True)
    git(checkout, "remote", "add", "origin", str(bare))
    (checkout / "README").write_text("deps\n", encoding="utf-8")
    git(checkout, "add", "-A")
    git(checkout, "-c", "user.name=stub", "-c", "user.email=stub@example.test", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "chore: start")
    return work, bare, checkout


def test_a_changed_lock_refreshes_deps_then_pushes_both(world, tmp_path, capsys):
    work, bare, checkout = deps_world(world, tmp_path)
    commit = commit_file(work, "Cargo.lock", "chore: lock")
    assert main("push", "-C", work) == 0
    out = capsys.readouterr().out
    assert "pushed deps" in out
    assert git(bare, "rev-parse", "deps") == git(checkout, "rev-parse", "HEAD")
    pin = (work / "pin.txt").read_text(encoding="utf-8").strip()
    assert pin == git(bare, "rev-parse", "deps")
    assert git(bare, "rev-parse", "main") == git(work, "rev-parse", "HEAD") != commit
    line = (work / "deps_refreshes.md").read_text(encoding="utf-8")
    assert line.startswith("- ") and "deps " in line and line.endswith("\n")
    assert git(work, "log", "-1", "--format=%an <%ae>") == f"{NAME} <{EMAIL}>"


def test_no_deps_leaves_the_branch_alone(world, tmp_path):
    work, bare, _ = deps_world(world, tmp_path)
    commit_file(work, "Cargo.lock", "chore: lock")
    assert main("push", "-C", work, "--no-deps") == 0
    assert subprocess.run(["git", "-C", str(bare), "rev-parse", "-q", "--verify", "deps"], capture_output=True).returncode != 0


def test_an_unrelated_change_does_not_touch_deps(world, tmp_path, capsys):
    work, bare, _ = deps_world(world, tmp_path)
    commit_file(work, "b.txt", "feat: b")
    assert main("push", "-C", work) == 0
    assert "deps: no lock file changed" in capsys.readouterr().out


# --- deps through the real build.py -------------------------------------------------------------------------

APP_LOCK = 'version = 4\n\n[[package]]\nname = "app"\nversion = "0.1.0"\n'


def real_lock(*, edge: bool = False) -> str:
    """APP_LOCK and the one registry crate the file mirror holds, with or without `app` depending on it."""
    edges = 'dependencies = ["dep"]\n' if edge else ""
    return (f'{APP_LOCK}{edges}\n[[package]]\nname = "dep"\nversion = "1.2.3"\n'
            f'source = "registry+https://github.com/rust-lang/crates.io-index"\nchecksum = "{CRATE_SHA}"\n')


def crate_bytes() -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for path, body in (("Cargo.toml", b'[package]\nname = "dep"\n'), ("src/lib.rs", b"")):
            info = tarfile.TarInfo(f"dep-1.2.3/{path}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return gzip.compress(out.getvalue(), mtime=0)


CRATE = crate_bytes()
CRATE_SHA = hashlib.sha256(CRATE).hexdigest()


def build_py(root, *args):
    tool = OVERLAY / "repo" / "tools" / "build.py"
    subprocess.run([sys.executable, str(tool), "--root", str(root), *args], check=True, capture_output=True)


def commit_tree(work, message):
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)


@pytest.fixture
def real_deps(world, tmp_path, monkeypatch):
    """A repository whose published deps branch covers its lock, with no deps worktree and no local deps branch."""
    work, bare = world
    for key, value in {"GIT_AUTHOR_NAME": NAME, "GIT_AUTHOR_EMAIL": EMAIL, "GIT_COMMITTER_NAME": NAME,
                       "GIT_COMMITTER_EMAIL": EMAIL, "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.autocrlf",
                       "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "commit.gpgsign",
                       "GIT_CONFIG_VALUE_1": "false"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("BUILD_DEPS", raising=False)
    mirror = tmp_path / "crates-mirror"
    mirror.mkdir()
    (mirror / "dep-1.2.3.crate").write_bytes(CRATE)
    monkeypatch.setenv("BUILD_CRATES_URL", mirror.as_uri() + "/{name}-{version}.crate")

    def publish(lock, cfg="[deps]\n"):
        (work / "tools").mkdir(exist_ok=True)
        (work / "tools" / "build.cfg").write_text(cfg, encoding="utf-8", newline="")
        (work / "tools" / "sdk.lock").write_text(f"core deps {'0' * 40} any - https://example.test/r.git\n",
                                                 encoding="utf-8", newline="")
        (work / "Cargo.lock").write_text(lock, encoding="utf-8", newline="")
        commit_tree(work, "chore: deps configuration")
        build_py(work, "deps", "init")
        build_py(work, "deps", "refresh")
        checkout = tmp_path / "work-deps"
        git(work, "push", "-q", "origin", "main", "deps")
        git(work, "worktree", "remove", "--force", str(checkout))
        git(work, "branch", "-q", "-D", "deps")
        return checkout

    return work, bare, publish


def change_lock(work, lock):
    (work / "Cargo.lock").write_text(lock, encoding="utf-8", newline="")
    commit_tree(work, "chore: lock")


def test_push_with_no_deps_folder_refreshes_on_the_deps_branch(real_deps, capsys):
    work, bare, publish = real_deps
    checkout = publish(APP_LOCK)
    change_lock(work, real_lock(edge=True))
    assert main("push", "-C", work) == 0, capsys.readouterr()
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "deps"
    assert git(bare, "rev-parse", "deps") == git(checkout, "rev-parse", "HEAD")
    assert "dep-1.2.3/Cargo.toml" in git(bare, "ls-tree", "-r", "--name-only", "deps", "crates")
    assert remote_main(bare) == git(work, "rev-parse", "HEAD")


PINNED = '[deps]\npin = { lock = "tools/sdk.lock", item = "core deps" }\n'


@pytest.mark.parametrize("cfg", ["[deps]\n", PINNED], ids=["branch", "pinned"])
def test_a_lock_change_deps_check_accepts_is_not_refreshed(real_deps, capsys, cfg):
    work, bare, publish = real_deps
    checkout = publish(real_lock(), cfg)
    deps = git(bare, "rev-parse", "deps")
    change_lock(work, real_lock(edge=True))  # a new edge to a crate already locked
    assert main("push", "-C", work) == 0, capsys.readouterr()
    assert "nothing to refresh" in capsys.readouterr().out
    assert git(bare, "rev-parse", "deps") == deps
    assert remote_main(bare) == git(work, "rev-parse", "HEAD")
    assert not checkout.exists()


def test_a_pin_that_does_not_cover_is_refreshed_though_the_branch_does(real_deps, capsys):
    work, bare, publish = real_deps
    publish(real_lock(), PINNED)
    empty = git(work, "rev-list", "--max-parents=0", "origin/deps")
    pins = work / "tools" / "sdk.lock"
    pins.write_text(f"core deps {empty} any - https://example.test/r.git\n", encoding="utf-8", newline="")
    change_lock(work, real_lock(edge=True))
    assert main("push", "-C", work) == 0, capsys.readouterr()
    assert empty not in git(bare, "show", "main:tools/sdk.lock")


def test_a_refused_refresh_after_main_says_what_was_pushed_and_what_was_not(world, tmp_path, capsys, monkeypatch):
    work, bare, _ = deps_world(world, tmp_path)
    monkeypatch.setenv("REFRESH_FAILS", "1")
    tip = commit_file(work, "Cargo.lock", "chore: lock")
    assert main("push", "-C", work) == 1
    err = capsys.readouterr().err
    assert "refused: " in err
    assert f"pushed: main {tip[:8]}; not pushed: deps" in err
    assert remote_main(bare) == tip


def test_a_refused_pin_commit_says_deps_went_and_main_did_not(world, tmp_path, capsys):
    work, bare, _ = deps_world(world, tmp_path)
    refuse = "import pathlib, sys; sys.exit(3 if pathlib.Path('pin.txt').exists() else 0)"
    project_file(work, f"[repo_guard]\npre_push = [[\"{Path(sys.executable).as_posix()}\", \"-c\", \"{refuse}\"]]\n")
    commit_tree(work, "chore: pre_push")
    tip = commit_file(work, "Cargo.lock", "chore: lock")
    assert main("push", "-C", work) == 1
    err = capsys.readouterr().err
    deps = git(bare, "rev-parse", "deps")
    assert f"pushed: main {tip[:8]}, deps {deps[:8]}; not pushed: main (1 commit above origin/main)" in err
    assert remote_main(bare) == tip


def test_a_refusal_before_any_push_reports_nothing_pushed(world, capsys, monkeypatch):
    work, _ = world
    commit_file(work, "b.txt", "feat: b")
    monkeypatch.setenv("LEAK_VERDICT", "FAIL (1 hits)")
    assert main("push", "-C", work) == 1
    assert "pushed:" not in capsys.readouterr().err


# --- ci -----------------------------------------------------------------------------------------------------


class FakeHost(guard.ReleaseHost):
    def __init__(self, results):
        super().__init__("https://example.test/o/r.git")
        self.results = list(results)
        self.refs = []

    def monitor_ci(self, ref, *, timeout=600):
        self.refs.append(ref)
        return self.results.pop(0)


def tags(path):
    return git(path, "tag", "--list", "ci-*").split()


def run_ci(work, host, jobs, topic="gate", extra=()):
    args = guard.build_parser().parse_args(["ci", "-C", str(work), *extra, topic])
    return guard.cmd_ci(args, host=host, jobs_of=jobs, sleep=lambda s: None)


def test_ci_prints_each_job_and_deletes_the_tag(world, capsys):
    work, bare = world
    host = FakeHost([{"status": "success", "run": {"databaseId": 7}, "message": "CI succeeded (u)"}])
    code = run_ci(work, host, lambda run_id, repo: ("success", [("linux", "success"), ("windows", "success")], ""))
    out = capsys.readouterr().out
    assert code == 0
    assert "  linux: success" in out and "  windows: success" in out
    assert host.refs[0].startswith("ci-gate-") and len(host.refs[0]) == len("ci-gate-") + 14
    assert tags(work) == [] and tags(bare) == []


def test_ci_failure_prints_the_failed_tail_and_still_deletes_the_tag(world, capsys):
    work, bare = world
    host = FakeHost([{"status": "failed", "run": {"databaseId": 8}, "message": "CI failure (u)"}])
    code = run_ci(work, host, lambda run_id, repo: ("failure", [("linux", "failure")], "test x ... FAILED"))
    out = capsys.readouterr().out
    assert code == 1 and "linux: failure" in out and "test x ... FAILED" in out
    assert tags(work) == [] and tags(bare) == []


def test_ci_deletes_the_tag_when_waiting_raises(world):
    work, bare = world

    class Broken(FakeHost):
        def monitor_ci(self, ref, *, timeout=600):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_ci(work, Broken([]), lambda *a: ("", [], ""))
    assert tags(work) == [] and tags(bare) == []


def test_ci_waits_for_the_run_to_appear(world):
    work, _ = world
    waiting = {"status": "unknown", "message": "No CI runs found for ref 'x'"}
    host = FakeHost([waiting, waiting, {"status": "success", "run": {"databaseId": 1}, "message": "ok"}])
    assert run_ci(work, host, lambda *a: ("success", [], "")) == 0
    assert len(host.refs) == 3


def test_ci_gives_up_after_the_find_timeout(world, capsys):
    work, bare = world
    waiting = {"status": "unknown", "message": "No CI runs found for ref 'x'"}
    host = FakeHost([waiting] * 50)
    assert run_ci(work, host, lambda *a: ("", [], ""), extra=["--find-timeout", "10", "--every", "5"]) == 1
    assert len(host.refs) == 3
    assert tags(bare) == []


def test_every_deps_input_is_followed(world, tmp_path):
    work, _ = world
    (work / "tools").mkdir(exist_ok=True)
    cfg = work / "tools" / "build.cfg"
    cfg.write_text(
        '[deps]\ncargo_lock = "unused/Cargo.lock"\n'
        '[[deps.vendor]]\nfolder = "crates"\nlock = "Cargo.lock"\n'
        '[[deps.vendor]]\nfolder = "crates-web"\nlock = "app/web/Cargo.lock"\n'
        '[[deps.vendor]]\nfolder = "crates-tool"\nitem = "app tool"\n'
        '[[deps.tree]]\nname = "lib"\nrepo = "o/lib"\npin = "tools/lib.json"\npath = "cdn/lib"\n'
        '[deps.pub]\nlock = "app/pubspec.lock"\n[deps.cdn]\nindex = "tools/cdn_files.json"\n',
        encoding="utf-8",
    )
    locks = lambda: guard.Guard(work).deps_locks()  # noqa: E731
    assert locks() == ["Cargo.lock", "app/web/Cargo.lock", "tools/sdk.lock", "app/pubspec.lock", "tools/lib.json", "tools/cdn_files.json"]
    cfg.write_text(cfg.read_text(encoding="utf-8") + '[sdk]\nlock = "tools/pins.lock"\n', encoding="utf-8")
    assert "tools/pins.lock" in locks() and "tools/sdk.lock" not in locks()


def test_the_sdk_lock_is_followed_only_for_a_vendored_crate_and_cargo_lock_without_vendors(world):
    work, _ = world
    (work / "tools").mkdir(exist_ok=True)
    cfg = work / "tools" / "build.cfg"
    cfg.write_text('[deps]\n[[deps.vendor]]\nfolder = "crates"\nlock = "Cargo.lock"\n', encoding="utf-8")
    assert guard.Guard(work).deps_locks() == ["Cargo.lock"]
    cfg.write_text('[deps]\n', encoding="utf-8")
    assert guard.Guard(work).deps_locks() == ["Cargo.lock"]
    cfg.write_text('[sdk]\nlock = "x"\n', encoding="utf-8")
    assert guard.Guard(work).deps_locks() == [], "no [deps] table, nothing to follow"


def test_a_changed_nested_lock_refreshes_deps(world, tmp_path, capsys):
    work, bare, checkout = deps_world(world, tmp_path)
    (work / "tools" / "build.cfg").write_text(
        '[deps]\n[[deps.vendor]]\nfolder = "crates"\nlock = "Cargo.lock"\n[[deps.vendor]]\nfolder = "crates-web"\nlock = "web/Cargo.lock"\n',
        encoding="utf-8",
    )
    (work / "web").mkdir()
    (work / "web" / "Cargo.lock").write_text("w1\n", encoding="utf-8")
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "chore: web")
    git(work, "push", "-q", "origin", "main")
    commit_file(work, "web/Cargo.lock", "chore: nested lock")
    assert main("push", "-C", work) == 0
    assert "pushed deps" in capsys.readouterr().out


# --- scan_allow ---------------------------------------------------------------------------------------------

FLAGGING_SCAN = '''\
import subprocess, sys
args = sys.argv[1:]
root = args[args.index("--root") + 1]
rows = []
for line in subprocess.run(["git", "-C", root, "rev-list", "--objects", "--all"], capture_output=True, text=True).stdout.splitlines():
    sha, _, path = line.partition(" ")
    if path.endswith(".wasm") or path.endswith(".exe"):
        rows.append((path.rsplit(".", 1)[1], sha, path))
for kind in sorted({r[0] for r in rows}):
    mine = [r for r in rows if r[0] == kind]
    print(f"FLAG {kind}: {len(mine)}")
    for _, sha, path in mine:
        print(f"  {sha[:10]} {10:>10}  {path}")
print(f"{'FAIL' if rows else 'PASS'}: {len(rows)} flagged, 9 paths scanned")
sys.exit(1 if rows else 0)
'''


def flagging_world(world, allow):
    work, bare = world
    (work / "tools").mkdir(exist_ok=True)
    (work / "tools" / "build.py").write_text(FLAGGING_SCAN, encoding="utf-8")
    project_file(work, "[repo_guard]\n" + allow)
    (work / "cdn").mkdir(exist_ok=True)
    (work / "cdn" / "a.wasm").write_text("a-wasm\n", encoding="utf-8")
    (work / "cdn" / "b.exe").write_text("b-exe\n", encoding="utf-8")
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: blobs")
    return work, bare


def test_scan_allow_lets_a_named_path_through_and_says_so(world, capsys):
    allow = '[[repo_guard.scan_allow]]\npath = "cdn/*.wasm"\nreason = "approved wasm"\n'
    work, bare = flagging_world(world, allow)
    (work / "cdn" / "b.exe").unlink()
    git(work, "rm", "-q", "--cached", "cdn/b.exe")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "--amend", "-m", "feat: blobs")
    git(work, "reflog", "expire", "--expire=now", "--all")
    git(work, "gc", "-q", "--prune=now")
    assert main("push", "-C", work) == 0
    out = capsys.readouterr().out
    assert "allowed: cdn/a.wasm (approved wasm)" in out
    assert remote_main(bare) == git(work, "rev-parse", "HEAD")


def test_scan_allow_still_refuses_everything_else(world, capsys):
    work, bare = flagging_world(world, '[[repo_guard.scan_allow]]\npath = "cdn/*.wasm"\nreason = "approved"\n')
    before = remote_main(bare)
    assert main("push", "-C", work) == 1
    cap = capsys.readouterr()
    assert "allowed: cdn/a.wasm (approved)" in cap.out
    assert "refused exe:" in cap.out and "cdn/b.exe" in cap.out
    assert remote_main(bare) == before


def test_scan_allow_kind_must_match(world, capsys):
    work, bare = flagging_world(world, '[[repo_guard.scan_allow]]\npath = "cdn/*"\nkind = "wasm"\n')
    assert main("push", "-C", work) == 1
    assert "refused exe:" in capsys.readouterr().out


def test_scan_allow_by_ref_needs_the_blob_on_that_ref(world, capsys):
    work, bare = world
    git(work, "checkout", "-q", "-b", "deps")
    (work / "cdn").mkdir()
    (work / "cdn" / "a.wasm").write_text("a-wasm\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "chore: wasm")
    git(work, "checkout", "-q", "main")
    (work / "tools").mkdir()
    (work / "tools" / "build.py").write_text(FLAGGING_SCAN, encoding="utf-8")
    project_file(work, '[repo_guard]\n[[repo_guard.scan_allow]]\npath = "cdn/*.wasm"\nref = "deps"\nreason = "on deps"\n')
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: tools")
    assert main("push", "-C", work) == 0
    assert "allowed: cdn/a.wasm (on deps)" in capsys.readouterr().out
    # the same blob committed on main under another path is not on deps
    (work / "cdn").mkdir()
    (work / "cdn" / "c.wasm").write_text("a-wasm\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: c")
    assert main("push", "-C", work) == 1


@pytest.mark.parametrize("other", ["a/x.wasm", "z/x.wasm"])
def test_scan_allow_needs_every_path_of_the_blob(world, capsys, other):
    work, bare = world
    (work / "tools").mkdir()
    (work / "tools" / "build.py").write_text(FLAGGING_SCAN, encoding="utf-8")
    project_file(work, '[repo_guard]\n[[repo_guard.scan_allow]]\npath = "cdn/*.wasm"\nreason = "approved"\n')
    for path in ("cdn/a.wasm", other):
        (work / path).parent.mkdir()
        (work / path).write_text("a-wasm\n", encoding="utf-8")
    git(work, "add", "-A", "-f")
    git(work, "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: two")
    before = remote_main(bare)
    assert main("push", "-C", work) == 1
    assert f"{other}" in capsys.readouterr().out
    assert remote_main(bare) == before


# --- push --branch ------------------------------------------------------------------------------------------


def test_push_branch_publishes_to_that_branch_only_and_fast_forwards(world, capsys):
    work, bare = world
    before = remote_main(bare)
    tip = commit_file(work, "d.txt", "chore: deps")
    assert main("push", "-C", work, "--branch", "deps") == 0
    assert git(bare, "rev-parse", "deps") == tip and remote_main(bare) == before
    git(work, "reset", "-q", "--hard", "HEAD~1")
    commit_file(work, "e.txt", "chore: other")
    assert main("push", "-C", work, "--branch", "deps") == 1
    assert "not a fast-forward of origin/deps" in capsys.readouterr().err
    assert git(bare, "rev-parse", "deps") == tip


def test_push_branch_runs_the_same_checks(world, capsys, monkeypatch):
    work, bare = world
    commit_file(work, "d.txt", "chore: deps", plain=True)
    assert main("push", "-C", work, "--branch", "deps") == 1
    assert "is by Someone Else" in capsys.readouterr().err
    git(work, "reset", "-q", "--hard", "HEAD~1")
    commit_file(work, "d.txt", "chore: deps")
    monkeypatch.setenv("LEAK_VERDICT", "FAIL (1 hits)")
    assert main("push", "-C", work, "--branch", "topic") == 1
    assert "leak-check" in capsys.readouterr().err
    assert git(bare, "branch", "--list", "topic") == ""


@pytest.mark.parametrize(("cfg", "branch"), [("", "deps"), ('[deps]\nbranch = "vendor"\n', "vendor")], ids=["default", "named"])
def test_push_branch_does_not_leak_check_the_deps_branch(world, monkeypatch, cfg, branch):
    work, bare = world
    if cfg:
        (work / "tools").mkdir(exist_ok=True)
        (work / "tools" / "build.cfg").write_bytes(cfg.encode())
        git(work, "add", "tools/build.cfg")
    tip = commit_file(work, "d.txt", "chore: deps")
    monkeypatch.setenv("LEAK_VERDICT", "FAIL (122 hits)")
    assert main("push", "-C", work, "--branch", branch) == 0
    assert git(bare, "rev-parse", branch) == tip
    assert main("push", "-C", work, "--branch", "other") == 1


def test_push_branch_still_scans_the_blobs_of_the_deps_branch(world, monkeypatch, capsys):
    work, bare = world
    commit_file(work, "d.txt", "chore: deps")

    def refuse(*_args, **_kwargs):
        raise guard.Refused("blob scan: 1 hit")

    monkeypatch.setattr(guard, "blob_scan", refuse)
    assert main("push", "-C", work, "--branch", "deps") == 1
    assert "blob scan" in capsys.readouterr().err
    assert git(bare, "branch", "--list", "deps") == ""


# --- watch --------------------------------------------------------------------------------------------------


def run_watch(work, listings, jobs, extra=()):
    args = guard.build_parser().parse_args(["watch", "-C", str(work), *extra])
    return guard.cmd_watch(args, runs_of=lambda sha, repo: listings.pop(0) if len(listings) > 1 else listings[0],
                           jobs_of=jobs, sleep=lambda s: None)


def one_run(number, name, status="completed"):
    return {"databaseId": number, "workflowName": name, "status": status}


def test_watch_follows_every_run_and_names_the_failed_jobs_last(world, capsys):
    work, _ = world
    listings = [[], [one_run(1, "Test", "in_progress")], [one_run(1, "Test"), one_run(2, "Docs", "queued")],
                [one_run(1, "Test"), one_run(2, "Docs")]]
    results = {1: ("failure", [("linux", "success"), ("pyz smoke", "failure")], "boom"),
               2: ("success", [("pages", "success")], "")}
    assert run_watch(work, listings, lambda run_id, repo: results[run_id]) == 1
    out = capsys.readouterr().out
    assert "Docs (run 2): success" in out
    assert out.strip().splitlines()[-1] == "FAILED: Test / pyz smoke (failure)"


def test_watch_passes_when_every_run_does(world, capsys):
    work, _ = world
    assert run_watch(work, [[one_run(1, "Test")]], lambda *a: ("success", [("linux", "success")], "")) == 0
    assert "PASSED: 1 run(s)" in capsys.readouterr().out


def test_watch_fails_with_no_run_or_one_that_never_ends(world, capsys):
    work, _ = world
    never = ["--find-timeout", "10", "--timeout", "10", "--every", "5"]
    assert run_watch(work, [[]], None, never) == 1
    assert "no workflow run" in capsys.readouterr().out
    assert run_watch(work, [[one_run(3, "Test", "in_progress")]], None, never) == 1
    assert "still running after 10s: Test (3)" in capsys.readouterr().out
