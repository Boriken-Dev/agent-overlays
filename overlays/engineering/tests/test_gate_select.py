"""`gate` beyond affected packages: changes since the branch point, owners, `when_lines`, `when_affected`, `slow_file`,
`by_rust_version`, `select` (Dart tests, mapped tests), `--plan` and the Linux leg's `when`."""
from __future__ import annotations

import pytest

from tools_env import no_machine_agent_files  # noqa: F401  (an autouse fixture)

import _affected as aff
import _gate
import _select
from test_affected import TEST, change, gate, metadata, packages_of, step, ws  # noqa: F401  (ws is a fixture)
from test_gate import git, repo, run, wsl_config, write_project  # noqa: F401  (repo is a fixture)


def toml_project(repo, text):
    (repo / ".agents").mkdir(exist_ok=True)
    (repo / ".agents" / "agent-tools.toml").write_text(text, encoding="utf-8")


# --- changes since the branch point --------------------------------------------------------------------------


def test_branch_changes_count_the_working_tree_and_untracked_files_against_the_merge_base(ws, tmp_path):
    repo, seen = ws
    # main moves on after the branch point: its change is not the branch's
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "checkout", "-q", "main")
    change(repo, "crates/leaf/src/lib.rs")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", "feature")
    (repo / "crates" / "core" / "src" / "lib.rs").write_text("edited\n", encoding="utf-8")  # uncommitted
    (repo / "crates" / "app" / "src" / "new.rs").write_text("new\n", encoding="utf-8")  # untracked
    write_project(repo, [step()], changes="branch")
    ok, lines = run(repo, tmp_path / "out")
    assert ok and packages_of(seen[0]["run"]) == ["core", "app", "tool"]
    write_project(repo, [step()])  # tip: origin/main against HEAD, which holds none of it
    seen.clear()
    run(repo, tmp_path / "out")
    assert packages_of(seen[0]["run"]) == ["leaf"]  # origin/main moved by a leaf change; HEAD lacks it


def test_owners_give_a_package_the_files_its_tests_load(ws, tmp_path):
    repo, seen = ws
    change(repo, "examples/providers/a.py")
    write_project(repo, [step()], owners=[{"path": "examples/providers/", "package": "leaf"}])
    ok, lines = run(repo, tmp_path / "out")
    assert ok and packages_of(seen[0]["run"]) == ["leaf"]
    assert "  leaf <- examples/providers/a.py" in lines


def test_an_owner_that_is_not_a_package_is_refused(ws, tmp_path):
    repo, seen = ws
    change(repo, "examples/providers/a.py")
    write_project(repo, [step()], owners=[{"path": "examples/", "package": "nope"}])
    with pytest.raises(_gate.GateError, match="not a workspace package"):
        run(repo, tmp_path / "out")


# --- when, when_lines, when_affected -------------------------------------------------------------------------


def test_when_excludes_with_a_bang_and_matches_a_regex_with_re(repo):
    paths = ["app/lib/a.dart", "app/native/b.dart", "crates/x/src/unix_sock.rs", "crates/x/src/lib.rs"]
    assert _gate.path_hits(["app/**", "!app/native/**"], paths) == ["app/lib/a.dart"]
    assert _gate.path_hits(["re:unix|linux"], paths) == ["crates/x/src/unix_sock.rs"]


def test_a_step_runs_for_a_changed_line_that_matches(ws, tmp_path):
    repo, seen = ws
    (repo / "crates" / "leaf" / "src" / "lib.rs").write_text("#[cfg(unix)]\nfn a() {}\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "feat: unix")
    plain = {"name": "plain", "run": "true"}
    gated = {"name": "linux", "run": "true", "when": ["re:linux"], "when_lines": ["cfg\\([^)]*unix"],
             "when_lines_in": ["**/*.rs"]}
    ok, lines = gate(repo, tmp_path, [plain, gated])
    assert ok and [s["name"] for s in seen] == ["plain", "linux"]
    (repo / "crates" / "leaf" / "src" / "lib.rs").write_text("fn a() {}\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "feat: not")
    seen.clear()
    ok, lines = gate(repo, tmp_path, [gated])
    assert seen == []  # the line is gone from the net change


def test_a_line_trigger_ignores_paths_outside_when_lines_in(ws, tmp_path):
    repo, seen = ws
    change(repo, "docs/d.md")
    (repo / "docs" / "d.md").write_text("cfg(unix)\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "docs: d")
    gated = {"name": "linux", "run": "true", "when_lines": ["cfg\\(unix"], "when_lines_in": ["**/*.rs"]}
    gate(repo, tmp_path, [gated])
    assert seen == []


def test_when_affected_runs_a_plain_step_only_when_a_named_package_is_reached(ws, tmp_path):
    repo, seen = ws
    change(repo, "crates/leaf/src/lib.rs")
    needs_app = {"name": "examples", "run": "cargo build --examples", "when_affected": ["app"]}
    needs_any = {"name": "fmt", "run": "cargo fmt --all --check", "when_affected": ["*"]}
    ok, lines = gate(repo, tmp_path, [needs_app, needs_any])
    assert [s["name"] for s in seen] == ["fmt"] and seen[0]["run"] == "cargo fmt --all --check"
    assert "AFFECTED examples: skipped (needs app)" in lines
    seen.clear()
    change(repo, "crates/core/src/lib.rs")
    gate(repo, tmp_path, [needs_app])
    assert [s["name"] for s in seen] == ["examples"]


# --- slow_file and by_rust_version ---------------------------------------------------------------------------


def test_slow_file_skips_its_rust_entries_even_for_a_whole_workspace_run(ws, tmp_path):
    repo, seen = ws
    (repo / ".agents").mkdir(exist_ok=True)
    (repo / ".agents" / "slow.txt").write_text("# why\nlive_  # slow\nflutter: a_test.dart\n", encoding="utf-8")
    change(repo, "crates/leaf/src/lib.rs")
    ok, lines = gate(repo, tmp_path, [step(slow_file=".agents/slow.txt")])
    assert seen[0]["run"][-3:] == ["--", "--skip", "live_"] and packages_of(seen[0]["run"]) == ["leaf"]
    seen.clear()
    change(repo, "Cargo.lock")
    gate(repo, tmp_path, [step(slow_file=".agents/slow.txt")])
    assert seen[0]["run"] == [*TEST.split(), "--", "--skip", "live_"]
    seen.clear()
    gate(repo, tmp_path, [step(slow_file=".agents/slow.txt")], full=True)
    assert seen[0]["run"] == TEST


def test_by_rust_version_runs_one_step_per_toolchain(ws, tmp_path, monkeypatch):
    repo, seen = ws
    meta = metadata(repo)
    for package in meta["packages"]:
        package["rust_version"] = "1.100" if package["name"] == "tool" else "1.89"
    monkeypatch.setattr(aff, "load_metadata", lambda cwd: meta)
    monkeypatch.setattr(_gate, "installed_toolchains", lambda: ["1.89-x86_64-pc-windows-msvc", "stable-x"])
    change(repo, "crates/core/src/lib.rs")
    clippy = {"name": "clippy", "run": "cargo +{toolchain} clippy --workspace -- -D warnings", "affected": True,
              "by_rust_version": True}
    ok, lines = gate(repo, tmp_path, [clippy])
    assert [s["name"] for s in seen] == ["clippy_1.89", "clippy_1.100.0"]
    assert seen[0]["run"] == ["cargo", "+1.89", "clippy", "-p", "app", "-p", "core", "--", "-D", "warnings"]
    assert seen[1]["run"][:6] == ["cargo", "+1.100.0", "clippy", "-p", "tool", "--"]


# --- select --------------------------------------------------------------------------------------------------


def dart_app(repo):
    app = repo / "app"
    (app / "lib" / "ui").mkdir(parents=True)
    (app / "test").mkdir()
    (app / "assets").mkdir()
    (app / "pubspec.yaml").write_text("name: demo\n", encoding="utf-8")
    (app / "lib" / "ui" / "page.dart").write_text("import 'package:demo/model.dart';\n", encoding="utf-8")
    (app / "lib" / "model.dart").write_text("class M {}\n", encoding="utf-8")
    (app / "lib" / "other.dart").write_text("class O {}\n", encoding="utf-8")
    (app / "test" / "page_test.dart").write_text("import 'package:demo/ui/page.dart';\n", encoding="utf-8")
    (app / "test" / "model_test.dart").write_text("import '../lib/model.dart';\n", encoding="utf-8")
    (app / "test" / "other_test.dart").write_text("import 'package:demo/other.dart';\n// logo.svg\n", encoding="utf-8")
    (app / "test" / "slow_test.dart").write_text("import 'package:demo/model.dart';\n", encoding="utf-8")
    (app / "assets" / "logo.svg").write_text("<svg/>\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: app")
    git(repo, "push", "-q", "origin", "main")


FLUTTER = {"name": "flutter", "run": "flutter test --no-pub {tests}", "cwd": "app", "select": {"dart": "app", "batch": 2}}


def test_dart_tests_are_those_that_import_a_changed_file_directly_or_through_one_file(repo, tmp_path):
    dart_app(repo)
    change(repo, "app/lib/model.dart")
    write_project(repo, [FLUTTER])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    plans = [line for line in lines if line.startswith("PLAN")]
    assert plans == ["PLAN flutter_1: flutter test --no-pub test/model_test.dart test/page_test.dart",
                     "PLAN flutter_2: flutter test --no-pub test/slow_test.dart"]


def test_a_change_in_a_package_the_app_takes_by_path_selects_the_tests_that_reach_it(repo, tmp_path):
    dart_app(repo)
    app, shared = repo / "app", repo / "clients" / "shared"
    (shared / "lib").mkdir(parents=True)
    (shared / "pubspec.yaml").write_text("name: shared\n", encoding="utf-8")
    (shared / "lib" / "rules.dart").write_text("class R {}\n", encoding="utf-8")
    (shared / "lib" / "unused.dart").write_text("class U {}\n", encoding="utf-8")
    pubspec = (app / "pubspec.yaml").read_text(encoding="utf-8")
    (app / "pubspec.yaml").write_text(pubspec + "dependencies:\n  shared:\n    path: ../clients/shared\n", encoding="utf-8")
    # model.dart passes it on, page.dart imports model.dart, page_test.dart imports page.dart.
    (app / "lib" / "model.dart").write_text("export 'package:shared/rules.dart';\n", encoding="utf-8")
    why: list[str] = []
    assert _select.dart_tests(app, ["../clients/shared/lib/rules.dart"], why) == [
        "test/model_test.dart", "test/page_test.dart", "test/slow_test.dart"]
    assert _select.dart_tests(app, ["../clients/shared/lib/unused.dart"], why) == []


def test_an_asset_a_test_names_selects_that_test_and_an_l10n_change_selects_all(repo, tmp_path):
    dart_app(repo)
    change(repo, "app/assets/logo.svg")
    write_project(repo, [{**FLUTTER, "select": {"dart": "app", "batch": 10}}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert "PLAN flutter: flutter test --no-pub test/other_test.dart" in lines
    change(repo, "app/lib/l10n/en.arb")
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert len([t for t in lines[0].split() if t.endswith("_test.dart")]) == 4


def test_the_slow_file_leaves_a_test_file_and_names_out_of_the_selection(repo, tmp_path):
    dart_app(repo)
    (repo / ".agents").mkdir(exist_ok=True)
    (repo / ".agents" / "slow.txt").write_text("flutter: slow_test.dart\nflutter: a long name\n", encoding="utf-8")
    change(repo, "app/lib/model.dart")
    write_project(repo, [{**FLUTTER, "select": {"dart": "app", "batch": 10}, "slow_file": ".agents/slow.txt"}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    plan = lines[0]
    assert "slow_test.dart" not in plan and "--name '^(?!.*(?:a\\ long\\ name)).*'" in plan


def test_exclude_and_only_split_a_selection_by_glob(repo, tmp_path):
    dart_app(repo)
    (repo / "app" / "test" / "page_web_test.dart").write_text("import 'package:demo/model.dart';\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: web test")
    git(repo, "push", "-q", "origin", "main")
    change(repo, "app/lib/model.dart")
    base = {**FLUTTER, "select": {"dart": "app", "batch": 10}}
    write_project(repo, [{**base, "select": {**base["select"], "exclude": ["**/*_web_test.dart"]}}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert "page_web_test" not in lines[0] and "model_test.dart" in lines[0]
    write_project(repo, [{**base, "select": {**base["select"], "only": ["**/*_web_test.dart"]}}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert lines[0] == "PLAN flutter: flutter test --no-pub test/page_web_test.dart"
    write_project(repo, [{**base, "select": {**base["select"], "only": ["**/nothing_test.dart"]}}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert lines[0].startswith("SKIP flutter")


def test_a_branch_that_reaches_no_dart_test_skips_the_step(repo, tmp_path):
    dart_app(repo)
    change(repo, "docs/x.md")
    write_project(repo, [{**FLUTTER, "when": ["app/**"]}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert lines[0].startswith("SKIP flutter")


def test_mapped_tests_run_once_each_when_they_exist(repo, tmp_path):
    (repo / "tools").mkdir()
    for name in ("build.py", "test_build.py", "lone.py", "test_other.py"):
        (repo / "tools" / name).write_text("\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: tools")
    git(repo, "push", "-q", "origin", "main")
    for name in ("build.py", "lone.py", "test_other.py"):
        change(repo, f"tools/{name}")
    mapping = [{"match": "(tools)/(?!test_)([^/]+)\\.py", "test": "\\1/test_\\2.py"},
               {"match": "(tools/test_[^/]+\\.py)", "test": "\\1"}]
    write_project(repo, [{"name": "py", "run": ["sh", "-c", "cd {test_dir} && python -m unittest {test_stem}"],
                          "select": {"map": mapping}}])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert [line for line in lines if line.startswith("PLAN")] == [
        "PLAN py_test_build: sh -c 'cd tools && python -m unittest test_build'",
        "PLAN py_test_other: sh -c 'cd tools && python -m unittest test_other'"]


def test_select_needs_its_placeholder(repo, tmp_path):
    dart_app(repo)
    change(repo, "app/lib/model.dart")
    write_project(repo, [{"name": "flutter", "run": "flutter test", "select": {"dart": "app"}}])
    with pytest.raises(_gate.GateError, match=r"needs `\{tests\}`"):
        run(repo, tmp_path / "out", plan_only=True)


def test_the_slow_list_reads_comments_files_and_names(tmp_path):
    path = tmp_path / "slow.txt"
    path.write_text("# c\nlive_  # why\nflutter: x_test.dart\nflutter: a.b\n\n", encoding="utf-8")
    slow = _select.Slow.read(path)
    assert (slow.rust, slow.dart_files, slow.dart_names) == (["live_"], ["x_test.dart"], ["a.b"])
    assert slow.name_regex() == "^(?!.*(?:a\\.b)).*"


# --- plan, base, the Linux leg -------------------------------------------------------------------------------


def test_plan_prints_the_commands_and_runs_nothing(ws, tmp_path):
    repo, seen = ws
    change(repo, "crates/leaf/src/lib.rs")
    write_project(repo, [step()])
    ok, lines = run(repo, tmp_path / "out", plan_only=True)
    assert ok and seen == []
    assert "PLAN test: cargo test -p leaf --all-features --no-fail-fast" in lines
    assert not (tmp_path / "gate.lock").exists()


def test_base_names_the_ref_the_changes_are_taken_against(ws, tmp_path):
    repo, seen = ws
    change(repo, "crates/leaf/src/lib.rs")
    write_project(repo, [step()])
    ok, lines = run(repo, tmp_path / "out", plan_only=True, base="HEAD")
    assert ok and any(line.startswith("AFFECTED test: no package") for line in lines)


def test_the_linux_leg_runs_only_for_linux_changes(ws, tmp_path):
    repo, seen = ws
    change(repo, "crates/leaf/src/lib.rs")
    linux = {"name": "test", "run": TEST, "affected": True, "when": ["re:unix|linux|pty"]}
    write_project(repo, [{"name": "x", "run": "true"}], wsl_steps=[linux])
    lines = []
    assert _gate.run_wsl(repo, out=tmp_path / "out", say=lines.append, plan_only=True)
    assert lines == ["SKIP wsl:test (no changed path or line asks for it)"]
    change(repo, "crates/leaf/src/unix_socket.rs")
    lines.clear()
    assert _gate.run_wsl(repo, out=tmp_path / "out", say=lines.append, plan_only=True)
    assert "PLAN wsl:test: cargo test -p leaf --all-features --no-fail-fast" in lines


def test_a_caller_that_holds_the_lock_takes_none(ws, tmp_path):
    repo, seen = ws
    change(repo, "crates/leaf/src/lib.rs")
    write_project(repo, [step()])
    lines = []
    holder = tmp_path / "gate.lock"
    holder.mkdir()  # held by the caller: a gate that waited for it would never end
    assert _gate.run_gate(repo, out=tmp_path / "out", say=lines.append, lock=_gate.NoLock())
    assert holder.is_dir() and packages_of(seen[0]["run"]) == ["leaf"]
