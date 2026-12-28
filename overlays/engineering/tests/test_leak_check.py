"""leak_check.py finds what it claims to, says when a class of pattern did not
run, and never reports "not examined" as PASS or FAIL.

Temp directories and a hermetic pattern file only. The strings the tool hunts
for are assembled from pieces, so this file does not contain them.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tools_env  # noqa: F401  (clears the session variables)

pytest = __import__("pytest")
duho = pytest.importorskip("duho")

TOOL = Path(__file__).resolve().parents[1] / "skills" / "leak-check" / "leak_check.py"
_spec = importlib.util.spec_from_file_location("leak_check", TOOL)
leak_check = importlib.util.module_from_spec(_spec)
# duho resolves a command's field annotations through sys.modules.
sys.modules[_spec.name] = leak_check
_spec.loader.exec_module(leak_check)

NOTES = "." + "agents"  # the private notes directory
PHASE = "Phase" + " 2"
DECISION = "D" + "46"
TRAILER = "Claude" + "-Session:"
PLAN_LABEL = "Plan" + " 13"
DECISION_LABEL = "Decision" + " 4"

# A marker no fixture contains by accident, and an allowlisted string that
# contains it: the pair is what makes the blanking test mean something.
MARKER = "zzprivatezz"
ALLOWED = "https://example.invalid/zzprivatezz"
INFRA_ID = "hermetic-host"
INFRA_RE = r"(?<![0-9A-Za-z_])zzlabhostzz(?![0-9A-Za-z_])"
INFRA_HIT = "zzlabhostzz"

GIT_ENV = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-C", str(cwd), *args],
        check=True, capture_output=True, env=GIT_ENV,
    )


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def run(target: str, *flags: str, stderr: bool = False) -> tuple[int, str]:
    """Build the command from an argument vector and call it; `stderr` folds
    the error stream into the returned text."""
    command = duho.parse(leak_check.LeakCheck, [target, *flags])
    buffer = io.StringIO()
    errors = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
        code = command()
    if not stderr:
        sys.stderr.write(errors.getvalue())
        return code, buffer.getvalue()
    return code, buffer.getvalue() + errors.getvalue()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="leakchk-test-")
        self.root = Path(self._tmp.name).resolve()
        # Without this every test would read the machine's own pattern file.
        self.patterns = self.root / "patterns.json"
        write(self.patterns, json.dumps({
            "personal": [MARKER],
            "public_allowlist": [ALLOWED],
            "infra": [{"id": INFRA_ID, "why": "fixture", "regex": INFRA_RE}],
        }) + "\n")
        self._saved_env = os.environ.get(leak_check.PATTERNS_ENV)
        os.environ[leak_check.PATTERNS_ENV] = str(self.patterns)

    def tearDown(self) -> None:
        if self._saved_env is None:
            os.environ.pop(leak_check.PATTERNS_ENV, None)
        else:
            os.environ[leak_check.PATTERNS_ENV] = self._saved_env
        self._tmp.cleanup()

    def empty_plans(self) -> Path:
        """A plans directory with no plans, isolating a test from whatever
        plans exist above the temp directory."""
        plans = self.root / "no-plans"
        plans.mkdir(exist_ok=True)
        return plans

    def repo(self, *files: tuple[str, str], name: str = "crate") -> Path:
        crate = self.root / name
        if not crate.exists():
            crate.mkdir()
            git(crate, "init", "-q")
        for rel, text in files:
            write(crate / rel, text)
        return crate

    def scan(self, target: Path, *extra: str) -> tuple[int, str]:
        return run(str(target), "--plans", str(self.empty_plans()), *extra)


class PlanHarvest(Base):
    def test_plans_are_found_above_the_repo(self) -> None:
        """A repository inside a workspace: the plans sit at the workspace
        root, outside it."""
        write(self.root / NOTES / "plans/completed/network_efficiency.md", "x\n")
        crate = self.repo(("src/transport.rs", "// see network_efficiency.md\n"))
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("plan basename 'network_efficiency.md'", out)

    def test_nested_plans_are_harvested(self) -> None:
        write(self.root / NOTES / "plans/completed/rdp_backend.md", "x\n")
        write(self.root / NOTES / "plans/on-hold/av1_encode.md", "x\n")
        distinctive, generic = leak_check.harvest_plan_names(
            self.root / NOTES / "plans")
        self.assertEqual(distinctive, {"rdp_backend", "av1_encode"})
        self.assertEqual(generic, set())

    def test_a_generic_basename_warns_and_a_distinctive_one_fails(self) -> None:
        write(self.root / NOTES / "plans/terminal.md", "x\n")
        write(self.root / NOTES / "plans/remote_engine.md", "x\n")
        crate = self.repo(("docs.md", "See terminal.md for the widget.\n"))
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("generic plan basename 'terminal.md'", out)

        write(crate / "docs.md", "See remote_engine.md for the widget.\n")
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_no_plans_is_incomplete_not_a_bare_pass(self) -> None:
        crate = self.repo(("src/lib.rs", "// nothing private here\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("NO PLAN BASENAMES WERE HARVESTED", out)
        # The verdict line carries it too: a truncated output shows only the end.
        self.assertIn("INCOMPLETE", out.strip().splitlines()[-1])

    def test_complex_status_folder_plans_are_harvested_without_an_index(self) -> None:
        write(self.root / NOTES / "plans/executing/queue_order/README.md", "# Queue order\n")
        crate = self.repo(("src/lib.rs", "// clean\n"))
        code, out = run(str(crate), "--gate")
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertNotIn("INCOMPLETE", out)
        write(crate / "src/lib.rs", "// see queue_order\n")
        code, out = run(str(crate), "--gate")
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("plan basename 'queue_order'", out)

    def test_status_folder_plans_are_found_from_a_linked_worktree(self) -> None:
        main = self.repo((".gitignore", NOTES + "/\n"), ("src/lib.rs", "// see queue_order\n"))
        git(main, "add", ".")
        git(main, "commit", "-qm", "init")
        write(main / NOTES / "plans/executing/queue_order.md", "# Queue order\n")
        write(self.root / NOTES / "plans/other_work.md", "x\n")  # a workspace's, above both: not the nearer one
        tree = self.root / "tree"
        git(main, "worktree", "add", "-q", "--detach", str(tree))
        code, out = run(str(tree), "--gate")
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertNotIn("INCOMPLETE", out)
        self.assertIn("plan basename 'queue_order'", out)


class WorkingTree(Base):
    def test_an_untracked_file_is_scanned(self) -> None:
        crate = self.repo(("src/tracked.rs", "// clean\n"))
        git(crate, "add", "src/tracked.rs")
        git(crate, "commit", "-qm", "add tracked")
        write(crate / "src/pixels.rs", "//! Layout as [[%s]] describes.\n" % DECISION)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/pixels.rs:1", out)

    def test_a_gitignored_file_is_not_scanned(self) -> None:
        """The ignored directory is deliberately not one the built-in prune
        list would skip anyway, so this proves git's ignore rules are used."""
        crate = self.repo(
            (".gitignore", "vendor-notes/\n"),
            ("vendor-notes/scratch.md", "// %s/plans/secret.md\n" % NOTES),
            ("src/lib.rs", "// clean\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertNotIn("scratch.md", out)


class NotARepo(Base):
    def test_a_non_repo_is_checked_with_its_own_gitignore(self) -> None:
        app = self.root / "app"
        write(app / ".gitignore", "build/\n")
        write(app / "lib/main.dart", "// see %s/findings/x.md\n" % NOTES)
        write(app / "build/gen.dart", "// [[%s]] in build output\n" % DECISION)
        code, out = self.scan(app)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("NOT a git repository", out)
        self.assertIn("lib/main.dart:1: .agents path", out)
        self.assertNotIn("build/gen.dart", out)

    def test_a_clean_non_repo_passes(self) -> None:
        app = self.root / "app"
        write(app / "lib/main.dart", "// nothing private\n")
        code, out = self.scan(app)
        self.assertEqual(code, leak_check.EXIT_OK, out)


class CannotCheckExit(Base):
    def test_a_missing_directory_is_exit_3(self) -> None:
        code, out = self.scan(self.root / "does-not-exist")
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)
        self.assertIn("CANNOT CHECK", out)

    def test_a_directory_with_no_readable_file_is_exit_3(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        code, out = self.scan(empty)
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)
        self.assertIn("NOT ONE FILE WAS READ", out)


class BuiltInPatterns(Base):
    def test_the_bare_public_filename_is_not_a_hit(self) -> None:
        crate = self.repo(("pyproject.toml", 'include = ["AGENTS.md"]\n'))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_a_relative_import_of_an_agents_module_is_not_a_path(self) -> None:
        crate = self.repo(("pkg/run.py",
                           "from .agents import Agent\nfrom ..agents import x\n"
                           "names = AgentSet().agents()\npath = 'x/.agents/plans'\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("pkg/run.py:4: .agents path", out)
        for line in ("pkg/run.py:1:", "pkg/run.py:2:", "pkg/run.py:3:"):
            self.assertNotIn(line, out)

    def test_notes_path_matches_either_slash_but_not_an_attribute(self) -> None:
        crate = self.repo(
            ("src/lib.rs", "// a\n// %s\\env\n// cfg%s = 3;\n" % (NOTES, NOTES)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: .agents path", out)
        self.assertNotIn("src/lib.rs:3", out)

    def test_decision_ids_both_spellings_and_no_false_positive(self) -> None:
        crate = self.repo(("src/lib.rs", "// as %s says\n// as [[%s]] says\n"
                                         "// on AMD64 and 0xD11\n"
                           % (DECISION, DECISION)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:1: decision id '%s'" % DECISION, out)
        self.assertIn("src/lib.rs:2: decision id '[[%s]]'" % DECISION, out)
        self.assertNotIn("src/lib.rs:3", out)

    def test_phase_phrasing(self) -> None:
        crate = self.repo(("src/lib.rs", "//! %s additions.\n" % PHASE))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("'Phase N'", out)


class CommitMessages(Base):
    def commit(self, message: str) -> Path:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", message)
        return crate

    def test_a_session_trailer_is_caught(self) -> None:
        code, out = self.scan(self.commit("feat: thing\n\n%s abc123" % TRAILER))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("session trailer '%s'" % TRAILER, out)

    def test_a_co_author_trailer_is_caught(self) -> None:
        trailer = "Co-Authored" + "-By: Some Assistant <a@example.invalid>"
        code, out = self.scan(self.commit("feat: thing\n\n%s" % trailer))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_private_note_patterns_in_an_unpushed_message_are_hits(self) -> None:
        write(self.root / NOTES / "plans/relay_support.md", "x\n")
        crate = self.commit("feat: as %s/plans/x.md says, %s, per %s" % (NOTES, PHASE, DECISION))
        write(crate / "src/more.rs", "// clean\n")
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "fix: finishes relay_support.md")
        code, out = run(str(crate), "--plans", str(self.root / NOTES / "plans"))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        for kind in (".agents path", "'Phase N'", "decision id", "plan basename"):
            self.assertIn(": %s " % kind, out)

    def test_a_pushed_message_is_checked_only_with_full(self) -> None:
        crate = self.commit("feat: %s of the work" % PHASE)
        remote = self.root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                       capture_output=True, env=GIT_ENV)
        git(crate, "remote", "add", "origin", str(remote))
        git(crate, "push", "-q", "origin", "HEAD:main")
        git(crate, "fetch", "-q", "origin")
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("0 unpushed for private-note patterns", out)
        for flag in ("--full", "--all"):
            code, out = self.scan(crate, flag)
            self.assertEqual(code, leak_check.EXIT_HITS, out)
            self.assertIn(": 'Phase N' ", out)

    def test_prose_mentioning_an_assistant_is_not_a_trailer(self) -> None:
        code, out = self.scan(self.commit("feat: written with claude, no trailer"))
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_generated_with_is_a_hit_only_as_a_footer(self) -> None:
        prose = "Generated with" + " the project's own identity, not the default"
        code, out = self.scan(self.commit("fix: identity\n\n%s" % prose))
        self.assertEqual(code, leak_check.EXIT_OK, out)

        footer = "Generated with" + " [Some Tool](https://example.invalid)"
        crate = self.repo(("src/more.rs", "// clean\n"))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "feat: more\n\n%s" % footer)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)


class PersonalMarkers(Base):
    def test_a_marker_is_a_hit_and_names_the_line(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n// /home/%s/devel\n" % MARKER))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: personal marker '%s'" % MARKER, out)
        self.assertNotIn("src/lib.rs:1", out)

    def test_an_allowlisted_string_is_blanked_before_matching(self) -> None:
        crate = self.repo(
            ("src/lib.rs", "// see %s\n// /home/%s\n" % (ALLOWED, MARKER)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: personal marker", out)
        self.assertNotIn("src/lib.rs:1", out)

    def test_an_allowlisted_id_is_also_blanked_in_badge_and_jni_spellings(self) -> None:
        write(self.patterns, json.dumps({
            "personal": [MARKER],
            "public_allowlist": ["net.%s.app" % MARKER, "%s-pr" % MARKER],
        }) + "\n")
        crate = self.repo((
            "src/jni.c",
            "void Java_net_%s_app_Main_run(void);\n"
            "![ci](https://img.shields.io/badge/%s--pr-blue)\n"
            "// /home/%s\n" % (MARKER, MARKER, MARKER)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/jni.c:3: personal marker", out)
        self.assertNotIn("src/jni.c:1", out)
        self.assertNotIn("src/jni.c:2", out)

    def test_no_pattern_file_is_incomplete_not_a_bare_pass(self) -> None:
        crate = self.repo(("src/lib.rs", "// nothing private\n"))
        code, out = self.scan(crate, "--patterns", str(self.root / "nope.json"))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("NO PERSONAL MARKERS WERE LOADED", out)
        self.assertIn("INCOMPLETE", out.strip().splitlines()[-1])

    def test_a_malformed_pattern_file_does_not_crash(self) -> None:
        bad = self.root / "bad.json"
        write(bad, "{not json\n")
        markers, _allowlist, gap = leak_check.load_personal_patterns(bad)
        self.assertEqual(markers, [])
        self.assertIsNotNone(gap)


class InfraRules(Base):
    def patterns_with(self, infra: list) -> Path:
        path = self.root / "infra-only.json"
        write(path, json.dumps({"personal": [MARKER], "infra": infra}) + "\n")
        return path

    def test_a_rule_hit_names_the_line_and_the_rule(self) -> None:
        crate = self.repo(
            ("src/lib.rs", "//! A console.\n//! Measured against %s.\n" % INFRA_HIT))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: internal infra [%s] '%s'"
                      % (INFRA_ID, INFRA_HIT), out)
        self.assertNotIn("src/lib.rs:1", out)

    def test_the_allowlist_applies_to_infra_rules_too(self) -> None:
        allowed = "https://example.invalid/%s" % INFRA_HIT
        write(self.patterns, json.dumps({
            "personal": [MARKER], "public_allowlist": [allowed],
            "infra": [{"id": INFRA_ID, "regex": INFRA_RE}],
        }) + "\n")
        crate = self.repo(("src/lib.rs", "// see %s\n// on %s\n" % (allowed, INFRA_HIT)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: internal infra", out)
        self.assertNotIn("src/lib.rs:1", out)

    def test_no_infra_key_is_incomplete_not_a_bare_pass(self) -> None:
        write(self.patterns, json.dumps({"personal": [MARKER]}) + "\n")
        crate = self.repo(("src/lib.rs", "// nothing internal\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("NO INTERNAL-INFRASTRUCTURE RULES WERE LOADED", out)
        self.assertIn("internal-infrastructure rules not checked",
                      out.strip().splitlines()[-1])

    def test_an_empty_infra_list_is_reported_as_no_rules(self) -> None:
        """Not as a compilation failure, which would send the reader looking
        for a broken regex that does not exist."""
        write(self.patterns, json.dumps({"personal": [MARKER], "infra": []}) + "\n")
        crate = self.repo(("src/lib.rs", "// nothing internal\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("declares no `infra` rules", out)
        self.assertNotIn("NONE of which compiled", out)

    def test_a_rule_that_does_not_compile_is_named_and_the_rest_run(self) -> None:
        write(self.patterns, json.dumps({
            "personal": [MARKER],
            "infra": [{"id": "broken", "regex": "([unclosed"},
                      {"id": INFRA_ID, "regex": INFRA_RE}],
        }) + "\n")
        crate = self.repo(("src/lib.rs", "// on %s\n" % INFRA_HIT))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("RULE DID NOT COMPILE", out)
        self.assertIn("broken", out)
        self.assertIn("internal infra [%s]" % INFRA_ID, out)
        self.assertIn("AN INFRA RULE DID NOT COMPILE", out)

    def test_a_rule_with_no_regex_is_reported(self) -> None:
        rules, gap, broken = leak_check.load_infra_rules(
            self.patterns_with([{"id": "no-pattern-here", "why": "x"}]))
        self.assertEqual(rules, [])
        self.assertIsNotNone(gap)
        self.assertTrue(any("no-pattern-here" in b for b in broken), broken)

    def test_ignorecase_is_opt_in(self) -> None:
        sensitive = leak_check.load_infra_rules(
            self.patterns_with([{"id": "cs", "regex": "labhost"}]))[0]
        insensitive = leak_check.load_infra_rules(self.patterns_with(
            [{"id": "ci", "regex": "labhost", "ignorecase": True}]))[0]
        self.assertIsNone(sensitive[0][1].search("LabHost"))
        self.assertIsNotNone(insensitive[0][1].search("LabHost"))


class ShipsNowhereMarker(Base):
    """Every test is paired: one that the marker works, one that it cannot be
    used to silence a tree that ships."""

    LEAK = "// see %s/plans/secret.md\n" % NOTES
    GOOD = "ships: nowhere\nreason: workspace machinery, nothing packages it\n"

    def tree(self, *, marker: str | None, cargo: str | None = None,
             remote: bool = False) -> Path:
        d = self.root / "tree"
        write(d / "src/lib.rs", self.LEAK)
        if cargo is not None:
            write(d / "Cargo.toml", cargo)
        if marker is not None:
            write(d / leak_check.OPTOUT_NAME, marker)
        if remote:
            git(d, "init", "-q")
            git(d, "remote", "add", "origin", "https://example.invalid/thing.git")
        return d

    def test_no_marker_means_the_leak_fails(self) -> None:
        code, out = self.scan(self.tree(marker=None))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_an_honoured_marker_passes_but_prints_every_hit(self) -> None:
        code, out = self.scan(self.tree(marker=self.GOOD))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("src/lib.rs:1: .agents path", out)
        self.assertIn("[ships-nowhere]", out)
        self.assertIn("NOT counted", out.strip().splitlines()[-1])

    def test_a_marker_cannot_exempt_a_package(self) -> None:
        d = self.tree(marker=self.GOOD,
                      cargo='[package]\nname = "thing"\nversion = "0.1.0"\n')
        code, out = self.scan(d)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("REFUSED", out)
        self.assertIn("Cargo.toml declares [package]", out)

    def test_a_workspace_only_manifest_is_not_shipping_evidence(self) -> None:
        d = self.tree(marker=self.GOOD, cargo='[workspace]\nmembers = ["a"]\n')
        code, out = self.scan(d)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertNotIn("REFUSED", out)

    def test_a_marker_cannot_exempt_a_tree_with_a_remote(self) -> None:
        code, out = self.scan(self.tree(marker=self.GOOD, remote=True))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("git remote(s) configured: origin", out)

    def test_a_marker_cannot_exempt_a_tree_with_a_manifest(self) -> None:
        d = self.tree(marker=self.GOOD)
        write(d / "pubspec.yaml", "name: app\n")
        code, out = self.scan(d)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("packaging manifest: pubspec.yaml", out)

    def test_a_marker_with_no_reason_is_refused(self) -> None:
        code, out = self.scan(self.tree(marker="ships: nowhere\nreason:\n"))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("no non-empty `reason:` line", out)

    def test_an_unrelated_file_of_that_name_does_not_exempt(self) -> None:
        code, out = self.scan(self.tree(marker="# notes to self\nowner: someone\n"))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("no `ships: nowhere` line", out)

    def test_the_marker_file_is_not_itself_scanned(self) -> None:
        d = self.root / "tree"
        write(d / "src/lib.rs", "// clean\n")
        write(d / "Cargo.toml", '[package]\nname = "t"\n')
        write(d / leak_check.OPTOUT_NAME,
              "ships: nowhere\nreason: it reads %s/env at runtime\n" % NOTES)
        code, out = self.scan(d)
        self.assertIn("REFUSED", out)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertFalse([line for line in out.splitlines()
                          if line.startswith(leak_check.OPTOUT_NAME + ":")], out)

    def test_an_honoured_marker_covers_infra_hits(self) -> None:
        d = self.root / "machinery"
        write(d / "run.py", "HOST = '%s'\n" % INFRA_HIT)
        write(d / leak_check.OPTOUT_NAME, self.GOOD)
        code, out = self.scan(d)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("[ships-nowhere] run.py:1: internal infra", out)


class CommitsOnly(Base):
    def test_it_skips_the_tree_and_still_catches_a_trailer(self) -> None:
        crate = self.repo(("src/lib.rs", "// see %s/plans/x.md\n" % NOTES))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "feat: thing\n\n%s abc123" % TRAILER)
        code, out = run(str(crate), "--commits-only")
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("session trailer '%s'" % TRAILER, out)
        self.assertNotIn("src/lib.rs", out)

    def test_on_a_non_repo_it_is_exit_3(self) -> None:
        app = self.root / "app"
        write(app / "main.py", "print(1)\n")
        code, out = run(str(app), "--commits-only")
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)


class OwnName(Base):
    """A repository naming itself is publishing its own name."""

    def test_the_top_level_directory_name_is_not_a_marker_hit(self) -> None:
        crate = self.repo(("src/lib.rs", "use %s::x;\n// src/%s/mod.rs\n" % (MARKER, MARKER)),
                          name=MARKER)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertNotIn(": personal marker", out)

    def test_the_header_counts_the_names_and_never_prints_them(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n"), name=MARKER)
        code, out = self.scan(crate)
        line = [l for l in out.splitlines() if l.startswith("own name:")]
        self.assertEqual(len(line), 1, out)
        self.assertIn("1 name(s) allowlisted", line[0])
        self.assertNotIn(MARKER, line[0])

    def test_a_manifest_name_is_allowlisted_in_both_spellings(self) -> None:
        manifests = (
            ("pyproject.toml", '[project]\nname = "%s-tools"\n' % MARKER),
            ("Cargo.toml", '[package]\nname = "%s-tools"\n' % MARKER),
            ("package.json", '{"name": "%s-tools"}\n' % MARKER),
        )
        for index, (manifest, text) in enumerate(manifests):
            with self.subTest(manifest=manifest):
                crate = self.repo((manifest, text), (
                    "src/lib.py", "import %s_tools\n# pip install %s-tools\n"
                                  "# /home/%s/devel\n" % (MARKER, MARKER, MARKER)),
                    name="crate%d" % index)
                code, out = self.scan(crate)
                self.assertEqual(code, leak_check.EXIT_HITS, out)
                self.assertIn("src/lib.py:3: personal marker", out)
                self.assertNotIn("src/lib.py:1", out)
                self.assertNotIn("src/lib.py:2", out)

    def test_a_short_own_name_does_not_blank_part_of_a_marker(self) -> None:
        crate = self.repo(("src/lib.rs", "// /home/%s\n" % MARKER), name="priv")
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:1: personal marker", out)

    def test_an_unreadable_manifest_is_ignored(self) -> None:
        crate = self.repo(("pyproject.toml", "[project\nname = \n"),
                          ("package.json", "{not json\n"), name=MARKER)
        self.assertEqual(leak_check.own_names(crate), [MARKER])

    def test_names_are_read_from_the_manifests(self) -> None:
        crate = self.repo(("pyproject.toml", '[project]\nname = "a_b-c"\n'))
        self.assertEqual(sorted(leak_check.own_names(crate)),
                         ["a-b-c", "a_b-c", "a_b_c", "crate"])

    def test_a_linked_worktree_has_the_main_checkouts_name(self) -> None:
        """The folder a worktree is in says nothing about the repository, whose name prefixes what it exports."""
        main = self.repo((".gitignore", NOTES + "/\n"),
                         ("src/lib.rs", "fn crate_queue_order() {}\n// calls queue_order\n"))
        git(main, "add", ".")
        git(main, "commit", "-qm", "init")
        write(main / NOTES / "plans/completed/queue_order.md", "# Queue order\n")
        tree = self.root / "tree"
        git(main, "worktree", "add", "-q", "--detach", str(tree))
        self.assertEqual(leak_check.own_names(tree), ["crate", "tree"])
        for checkout in (main, tree):
            code, out = run(str(checkout), "--gate")
            self.assertEqual(code, leak_check.EXIT_OK, out)


class ManifestExclusion(Base):
    def test_an_exclusion_entry_in_a_manifest_is_not_a_hit(self) -> None:
        crate = self.repo(
            ("pyproject.toml", '[tool.hatch.build.targets.sdist]\n'
                               'exclude = ["/.*", "/%s"]\nignore = [\'%s/**\', "**/%s"]\n'
                               % (NOTES, NOTES, NOTES)),
            ("Cargo.toml", '[package]\nname = "crate"\nexclude = ["%s/"]\n' % NOTES),
            ("package.json", '{"name": "crate", "files": ["lib", "!%s"]}\n' % NOTES),
            ("MANIFEST.in", "prune %s\nglobal-exclude %s/*\n" % (NOTES, NOTES)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_any_other_mention_in_a_manifest_is_still_a_hit(self) -> None:
        crate = self.repo(
            ("pyproject.toml", '# see %s/plans/x.md\ninclude = ["%s/plans/x.md"]\n'
                               % (NOTES, NOTES)),
            ("MANIFEST.in", "include %s/env\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        for where in ("pyproject.toml:1:", "pyproject.toml:2:", "MANIFEST.in:1:"):
            self.assertIn("%s .agents path" % where, out)

    def test_the_same_entry_outside_a_manifest_is_a_hit(self) -> None:
        crate = self.repo(("config.toml", 'exclude = ["/%s"]\n' % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("config.toml:1: .agents path", out)


class StoreRefusal(Base):
    def setUp(self) -> None:
        super().setUp()
        self.store = self.root / "store"
        self.store.mkdir()
        write(self.store / "kb/NOTES.md", "see %s/plans/x.md\n" % NOTES)
        self._saved_home = os.environ.get("AGENTS_HOME")
        os.environ["AGENTS_HOME"] = str(self.store)

    def tearDown(self) -> None:
        if self._saved_home is None:
            os.environ.pop("AGENTS_HOME", None)
        else:
            os.environ["AGENTS_HOME"] = self._saved_home
        super().tearDown()

    def test_the_store_itself_is_refused(self) -> None:
        for flags in ((), ("--commits-only",)):
            with self.subTest(flags=flags):
                code, out = self.scan(self.store, *flags)
                self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)
                self.assertIn("agent store", out)
                self.assertIn("private by design", out)

    def test_a_directory_inside_the_store_is_refused(self) -> None:
        code, out = self.scan(self.store / "kb")
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)

    def test_a_worktree_of_the_store_repository_is_refused(self) -> None:
        git(self.store, "init", "-q")
        git(self.store, "add", ".")
        git(self.store, "commit", "-qm", "store")
        worktree = self.root / "project-notes"
        git(self.store, "worktree", "add", "-q", "-b", "project", str(worktree))
        code, out = self.scan(worktree)
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)
        self.assertIn("checkout of the agent store's repository", out)

    def test_a_repository_beside_the_store_is_checked(self) -> None:
        git(self.store, "init", "-q")
        crate = self.repo(("src/lib.rs", "// clean\n"))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_a_store_inside_another_checkout_does_not_claim_it(self) -> None:
        outer = self.repo(("app/main.py", "print(1)\n"), name="outer")
        store = outer / "store"
        store.mkdir()
        os.environ["AGENTS_HOME"] = str(store)
        code, out = self.scan(outer / "app")
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_without_agents_home_the_store_is_under_home(self) -> None:
        home = self.root / "home"
        write(home / NOTES / "kb/NOTES.md", "notes\n")
        saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ.pop("AGENTS_HOME", None)
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
        try:
            code, out = self.scan(home / NOTES)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(code, leak_check.EXIT_CANNOT_CHECK, out)


class ModelCoauthorOption(Base):
    COAUTHOR = "Co-Authored" + "-By: Some Model <noreply@example.invalid>"
    SESSION = TRAILER + " abc123"
    URL = "https://claude.ai/code/" + "session_abc123"

    def crate_with(self, message: str, option: str = "") -> Path:
        self.root = Path(tempfile.mkdtemp(dir=self._tmp.name))
        crate = self.repo((".gitignore", NOTES + "\n"), ("src/lib.rs", "// clean\n"))
        if option:
            write(crate / NOTES / leak_check.EXEMPTIONS_NAME, option)
        git(crate, "add", ".")
        git(crate, "commit", "-qm", message)
        return crate

    def test_off_by_default_every_attribution_is_a_hit(self) -> None:
        for what in (self.COAUTHOR, self.SESSION, self.URL):
            with self.subTest(what=what):
                code, out = self.scan(self.crate_with("feat: x\n\n" + what))
                self.assertEqual(code, leak_check.EXIT_HITS, out)
                self.assertIn("session trailer", out)

    def test_set_false_is_the_same_as_off(self) -> None:
        crate = self.crate_with("feat: x\n\n" + self.COAUTHOR,
                                "allow_model_coauthor = false\n")
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_on_lets_a_co_author_trailer_through(self) -> None:
        crate = self.crate_with("feat: x\n\n" + self.COAUTHOR,
                                "allow_model_coauthor = true\n")
        for flags in ((), ("--commits-only",)):
            with self.subTest(flags=flags):
                code, out = self.scan(crate, *flags)
                self.assertEqual(code, leak_check.EXIT_OK, out)
                self.assertIn("allow_model_coauthor", out)

    def test_on_still_flags_a_session_trailer_and_a_session_url(self) -> None:
        for what in (self.SESSION, self.URL):
            with self.subTest(what=what):
                crate = self.crate_with("feat: x\n\n" + what,
                                        "allow_model_coauthor = true\n")
                code, out = self.scan(crate)
                self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_on_flags_a_session_next_to_a_co_author(self) -> None:
        for message in ("feat: x\n\n%s\n%s" % (self.COAUTHOR, self.SESSION),
                        "feat: x\n\n%s\n%s" % (self.COAUTHOR, self.URL),
                        "feat: x\n\n%s %s" % (self.COAUTHOR, self.URL)):
            with self.subTest(message=message):
                crate = self.crate_with(message, "allow_model_coauthor = true\n")
                code, out = self.scan(crate)
                self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_a_value_that_is_not_a_boolean_is_a_usage_error(self) -> None:
        crate = self.crate_with("feat: x", 'allow_model_coauthor = "yes"\n')
        code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
        self.assertEqual(code, leak_check.EXIT_USAGE, out)


class Exemptions(Base):
    def exempting(self, *classes: str, files: tuple = ()) -> Path:
        crate = self.repo((".gitignore", NOTES + "\n"), *files)
        write(crate / NOTES / leak_check.EXEMPTIONS_NAME,
              "exempt = [%s]\n" % ", ".join(json.dumps(c) for c in classes))
        return crate

    def test_an_exempt_class_does_not_count_and_is_counted_per_file(self) -> None:
        crate = self.exempting("'Phase N'", "decision id", "plan label", files=(
            ("src/lib.rs", "// %s\n// as %s says\n// %s and %s\n"
                           % (PHASE, DECISION, PLAN_LABEL, PHASE)),))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("EXEMPT src/lib.rs: 2 'Phase N', 1 decision id, 1 plan label", out)
        self.assertIn(leak_check.EXEMPTIONS_NAME, out.split("\n\n")[0])
        self.assertIn("4 hits exempt", out.strip().splitlines()[-1])

    def test_other_classes_still_count(self) -> None:
        crate = self.exempting("'Phase N'", files=(
            ("src/lib.rs", "// %s\n// see %s/plans/x.md\n// /home/%s\n"
                           % (PHASE, NOTES, MARKER)),))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:2: .agents path", out)
        self.assertIn("src/lib.rs:3: personal marker", out)
        self.assertNotIn("src/lib.rs:1: 'Phase N'", out)

    def test_commit_messages_are_exempt_too(self) -> None:
        crate = self.exempting("'Phase N'", files=(("src/lib.rs", "// clean\n"),))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "feat: %s of the work" % PHASE)
        for flags in ((), ("--commits-only",)):
            with self.subTest(flags=flags):
                code, out = self.scan(crate, *flags)
                self.assertEqual(code, leak_check.EXIT_OK, out)
                self.assertRegex(out, r"EXEMPT commit [0-9a-f]{12}: 1 'Phase N'")

    def test_an_unknown_class_is_a_usage_error_naming_the_known_ones(self) -> None:
        for bad in ("phase", "personal marker", "session trailer"):
            with self.subTest(bad=bad):
                crate = self.exempting(bad, files=(("src/lib.rs", "// clean\n"),))
                code, out = run(str(crate), "--plans", str(self.empty_plans()),
                                stderr=True)
                self.assertEqual(code, leak_check.EXIT_USAGE, out)
                for known in leak_check.EXEMPTABLE:
                    self.assertIn(repr(known), out)

    def test_no_file_exempts_nothing(self) -> None:
        crate = self.repo(("src/lib.rs", "// %s\n" % PHASE))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertNotIn("EXEMPT", out)


class PlanLabels(Base):
    def test_a_plan_or_decision_label_is_a_hit(self) -> None:
        crate = self.repo(("src/lib.rs", "// from %s\n// per %s\n"
                                         "// plan 13, Planet 5, Plan B, C11, M10\n"
                           % (PLAN_LABEL, DECISION_LABEL)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:1: plan label %r" % PLAN_LABEL, out)
        self.assertIn("src/lib.rs:2: plan label %r" % DECISION_LABEL, out)
        self.assertNotIn("src/lib.rs:3", out)

    def test_a_label_in_an_unpushed_message_is_a_hit(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "fix: finishes %s" % PLAN_LABEL)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn(": plan label %r" % PLAN_LABEL, out)


class TheCommand(unittest.TestCase):
    def test_script_runs_from_command_line(self) -> None:
        """End to end through the real command line, with an empty agent store
        so nothing from the machine is discovered."""
        with tempfile.TemporaryDirectory(prefix="leakchk-cmd-") as tmp:
            root = Path(tmp).resolve()
            app = root / "app"
            write(app / "main.py", "print(1)\n")
            env = dict(GIT_ENV, AGENTS_HOME=str(root / "store"),
                       HOME=str(root), USERPROFILE=str(root))
            env.pop("AGENTS_PROJECT_ROOT", None)
            out = subprocess.run(
                [sys.executable, str(TOOL), str(app), "--commits-only"],
                capture_output=True, text=True, env=env, cwd=str(root))
            self.assertEqual(out.returncode, leak_check.EXIT_CANNOT_CHECK,
                             out.stdout + out.stderr)
            self.assertIn("CANNOT CHECK", out.stdout)


class AgentsPathsRule(Base):
    """`[agents_paths]`: a path into the private store is never waived; allowed files may name the directory."""

    def strict(self, allow: str, *files: tuple, exempt: str = "") -> Path:
        crate = self.repo((".gitignore", NOTES + "\n"), *files)
        write(crate / NOTES / leak_check.EXEMPTIONS_NAME,
              exempt + "[agents_paths]\nallow = %s\n" % allow)
        return crate

    def test_a_path_into_the_private_store_is_a_hit_even_in_an_allowed_file_and_when_exempted(self) -> None:
        crate = self.strict('["docs/**"]', ("docs/a.md", "see %s/plans/x.md\n" % NOTES),
                            ("src/b.md", "see %s/kb/y.md\n" % NOTES),
                            exempt='exempt = [".agents path"]\n')
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("docs/a.md:1: private store path", out)
        self.assertIn("src/b.md:1: private store path", out)

    def test_a_plain_mention_is_allowed_only_in_an_allowed_file(self) -> None:
        crate = self.strict('["docs/agents.md", "tool/"]', ("docs/agents.md", "the %s directory\n" % NOTES),
                            ("tool/x.md", "the %s directory\n" % NOTES),
                            ("docs/other.md", "the %s directory\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("docs/other.md:1: .agents path", out)
        self.assertNotIn("docs/agents.md:1", out)
        self.assertNotIn("tool/x.md:1", out)

    def test_every_private_directory_is_named(self) -> None:
        names = ("plans findings decisions kb tools references scratch reviews assets flows ideas research skills "
                 "notes NOTES TODO AGENTS").split()
        crate = self.strict("[]", *[("f%d.md" % i, "%s/%s\n" % (NOTES, n)) for i, n in enumerate(names)])
        code, out = self.scan(crate)
        self.assertEqual(out.count("private store path"), len(names), out)

    def test_a_public_directory_that_happens_to_follow_is_not_a_private_path(self) -> None:
        crate = self.strict("[]", ("a.md", "%s/skillset is fine\n" % NOTES),
                            ("b.md", "%s/config.toml\n" % NOTES))
        code, out = self.scan(crate)
        self.assertNotIn("private store path", out)

    def test_without_the_table_nothing_changes(self) -> None:
        crate = self.repo((".gitignore", NOTES + "\n"), ("a.md", "see %s/plans/x.md\n" % NOTES))
        code, out = self.scan(crate)
        self.assertIn("a.md:1: .agents path", out)
        self.assertNotIn("private store path", out)

    def test_a_malformed_table_is_a_usage_error(self) -> None:
        crate = self.repo((".gitignore", NOTES + "\n"), ("a.md", "x\n"))
        write(crate / NOTES / leak_check.EXEMPTIONS_NAME, "[agents_paths]\nallowed = []\n")
        code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
        self.assertEqual(code, leak_check.EXIT_USAGE, out)


class PublicConventionAllowFile(Base):
    """`.leak-check-allow`: the public `.agents` convention, per file glob and exact phrase; the private store never."""

    ALLOW = (
        "[[allow]]\n"
        'files = ["src/**", "docs/*.md"]\n'
        'phrases = ["%(n)s/skills", "%(n)s/AGENTS.md", "%(n)s"]\n'
        'reason = "the project reads an agent project folder"\n'
    ) % {"n": NOTES}

    def crate(self, *files: tuple[str, str], allow: str | None = None) -> Path:
        crate = self.repo((".gitignore", NOTES + "\n"), *files)
        write(crate / leak_check.ALLOW_NAME, self.ALLOW if allow is None else allow)
        return crate

    def usage(self, crate: Path) -> str:
        code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
        self.assertEqual(code, leak_check.EXIT_USAGE, out)
        return out

    def test_a_public_phrase_in_an_allowed_file_passes_and_is_reported(self) -> None:
        crate = self.crate(("src/a.rs", "// reads %s/skills and %s/AGENTS.md\n" % (NOTES, NOTES)),
                           ("docs/b.md", "the %s folder\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("ALLOWED 3 by entry 1: the project reads an agent project folder", out)
        self.assertIn("3 occurrences allowed by .leak-check-allow", out)

    def test_the_same_phrase_outside_the_globs_is_a_hit(self) -> None:
        crate = self.crate(("src/a.rs", "// %s/skills\n" % NOTES), ("other/b.rs", "// %s/skills\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("other/b.rs:1: .agents path", out)
        self.assertNotIn("src/a.rs:1", out)

    def test_a_phrase_not_listed_is_a_hit_even_in_an_allowed_file(self) -> None:
        crate = self.crate(("src/a.rs", "// %s/hooks.json\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/a.rs:1: .agents path", out)

    def test_a_private_store_path_in_an_allowed_file_still_fails(self) -> None:
        names = "plans scratch references kb findings decisions tools bin overlays".split()
        crate = self.crate(*[("src/f%d.rs" % i, "// %s/%s/x\n" % (NOTES, n)) for i, n in enumerate(names)],
                           ("src/g.rs", "// %s/{kb,plans}\n" % NOTES), ("src/h.rs", "// %s/*.md\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        for i in range(len(names)):
            self.assertIn("src/f%d.rs:1: .agents path" % i, out)
        self.assertIn("src/g.rs:1", out)
        self.assertIn("src/h.rs:1", out)

    def test_one_allowed_and_one_private_occurrence_on_a_line_is_a_hit(self) -> None:
        crate = self.crate(("src/a.rs", "// %s/skills, %s/plans\n" % (NOTES, NOTES)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/a.rs:1", out)

    def test_a_phrase_naming_a_private_folder_is_a_usage_error(self) -> None:
        crate = self.crate(("src/a.rs", "x\n"), allow=self.ALLOW.replace(NOTES + "/skills", NOTES + "/plans"))
        self.assertIn("never allowed", self.usage(crate))

    def test_an_entry_without_a_reason_is_a_usage_error(self) -> None:
        crate = self.crate(("src/a.rs", "x\n"),
                           allow='[[allow]]\nfiles = ["src/**"]\nphrases = ["%s"]\n' % NOTES)
        self.assertIn("reason", self.usage(crate))
        crate = self.crate(allow='[[allow]]\nfiles = ["src/**"]\nphrases = ["%s"]\nreason = "  "\n' % NOTES)
        self.usage(crate)

    def test_an_entry_without_files_or_phrases_or_with_an_odd_phrase_is_a_usage_error(self) -> None:
        for body in ('phrases = ["%s"]\n' % NOTES, 'files = ["src/**"]\n',
                     'files = ["src/**"]\nphrases = ["%s/skills/x"]\n' % NOTES,
                     'files = ["src/**"]\nphrases = ["skills"]\n'):
            crate = self.crate(("src/a.rs", "x\n"), allow='[[allow]]\n%sreason = "r"\n' % body)
            self.usage(crate)

    def test_a_phrase_that_matched_nothing_is_reported_stale(self) -> None:
        crate = self.crate(("src/a.rs", "// %s/skills\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("STALE", out)
        self.assertIn("'%s/AGENTS.md' matched nothing" % NOTES, out)
        self.assertNotIn("'%s/skills' matched nothing" % NOTES, out)

    def test_without_the_file_nothing_changes(self) -> None:
        crate = self.repo((".gitignore", NOTES + "\n"), ("src/a.rs", "// %s/skills\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertNotIn("ALLOWED", out)

    def test_the_allow_file_itself_is_not_scanned(self) -> None:
        crate = self.crate(("src/a.rs", "x\n"))
        code, out = self.scan(crate)
        self.assertNotIn(leak_check.ALLOW_NAME + ":1", out)


class AllowFileInMessages(Base):
    ALLOW = PublicConventionAllowFile.ALLOW
    crate = PublicConventionAllowFile.crate

    def message(self, text: str) -> Path:
        crate = self.crate(("src/a.rs", "x\n"))
        git(crate, "add", ".")
        git(crate, "commit", "-q", "-m", text)
        return crate

    def test_a_listed_phrase_in_a_message_is_allowed(self) -> None:
        crate = self.message("feat: read %s/skills" % NOTES)
        for extra in ((), ("--commits-only",)):
            code, out = self.scan(crate, *extra)
            self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_an_unlisted_path_in_a_message_still_fails(self) -> None:
        crate = self.message("docs: see %s/plans/x.md" % NOTES)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn(".agents path", out)


class PrivateAllowEntries(Base):
    """`[[allow]]` in the private leak-check.toml: one text of one class in the files of one glob."""

    OS_NAME = "Plan" + " 9"

    def entry(self, cls: str, match: str, files: str = "data/**", reason: str = "public data") -> str:
        return "[[allow]]\nfiles = %s\nclass = %s\nmatch = %s\nreason = %s\n" % tuple(
            map(json.dumps, (files, cls, match, reason)))

    def crate(self, toml: str, *files: tuple[str, str]) -> Path:
        crate = self.repo((".gitignore", NOTES + "\n"), *files)
        write(crate / NOTES / leak_check.EXEMPTIONS_NAME, toml)
        return crate

    def three(self) -> str:
        return (self.entry("personal marker", MARKER, reason="a service name") + self.entry(INFRA_ID, INFRA_HIT)
                + self.entry("plan label", self.OS_NAME, reason="the operating system"))

    def test_the_allowed_text_passes_and_each_entry_is_counted(self) -> None:
        crate = self.crate(self.three(), ("data/services.txt", "%s 465/tcp\n%s cpu port\n%s %s\n"
                                          % (MARKER, self.OS_NAME, INFRA_HIT, INFRA_HIT)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("ALLOWED 1 by leak-check.toml entry 1: a service name", out)
        self.assertIn("ALLOWED 2 by leak-check.toml entry 2: public data", out)
        self.assertIn("ALLOWED 1 by leak-check.toml entry 3: the operating system", out)
        self.assertIn("4 occurrences allowed by leak-check.toml", out.strip().splitlines()[-1])
        self.assertNotIn("STALE", out)

    def test_another_file_or_another_text_of_the_class_is_still_a_hit(self) -> None:
        crate = self.crate(self.three(), ("src/a.txt", "%s\n%s\n" % (MARKER, self.OS_NAME)),
                           ("data/b.txt", "%s then %s\n" % (self.OS_NAME, PLAN_LABEL)))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/a.txt:1: personal marker %r" % MARKER, out)
        self.assertIn("src/a.txt:2: plan label %r" % self.OS_NAME, out)
        self.assertIn("data/b.txt:1: plan label %r" % PLAN_LABEL, out)
        self.assertNotIn("data/b.txt:1: plan label %r" % self.OS_NAME, out)

    def test_an_entry_that_matched_nothing_is_stale(self) -> None:
        crate = self.crate(self.three(), ("data/a.txt", "%s\n" % self.OS_NAME))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        self.assertIn("STALE leak-check.toml: entry 1 personal marker %r matched nothing in its files" % MARKER, out)
        self.assertNotIn("entry 3 plan label %r matched nothing" % self.OS_NAME, out)

    def test_a_path_into_the_private_store_can_never_be_allowed(self) -> None:
        for cls, match in (("private store path", NOTES + "/plans"), (".agents path", NOTES + "/plans")):
            with self.subTest(cls=cls):
                crate = self.crate(self.entry(cls, match), ("data/a.txt", "x\n"))
                code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
                self.assertEqual(code, leak_check.EXIT_USAGE, out)
                self.assertIn("never allowed", out)
        strict = "[agents_paths]\nallow = []\n" + self.entry(".agents path", NOTES + "/skills")
        crate = self.crate(strict, ("data/a.txt", "%s/skills\n" % NOTES))
        code, out = self.scan(crate)
        self.assertIn("data/a.txt:1: private store path", out)

    def test_an_agents_path_can_be_allowed_like_any_class(self) -> None:
        crate = self.crate(self.entry(".agents path", NOTES + "/skills"),
                           ("data/a.txt", "%s/skills\n" % NOTES), ("data/b.txt", "%s/hooks.json\n" % NOTES))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertNotIn("data/a.txt:1", out)
        self.assertIn("data/b.txt:1: .agents path", out)

    def test_a_credential_rule_can_never_be_allowed(self) -> None:
        for rule in ({"id": "ci-token", "regex": INFRA_RE}, {"id": "admin-login", "regex": INFRA_RE, "credential": True}):
            with self.subTest(rule=rule["id"]):
                write(self.patterns, json.dumps({"personal": [MARKER], "infra": [rule]}))
                crate = self.crate(self.entry(rule["id"], INFRA_HIT), ("data/a.txt", "x\n"))
                code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
                self.assertEqual(code, leak_check.EXIT_USAGE, out)
                self.assertIn("credential", out)
                self.assertIn("never allowed", out)

    def test_an_incomplete_or_unknown_entry_is_a_usage_error(self) -> None:
        good = self.entry("plan label", self.OS_NAME)
        for bad in (good.replace('reason = "public data"\n', ""), good.replace('files = "data/**"\n', ""),
                    good.replace("plan label", "plan lable"), good.replace('"public data"', '" "')):
            with self.subTest(bad=bad):
                crate = self.crate(bad, ("data/a.txt", "x\n"))
                code, out = run(str(crate), "--plans", str(self.empty_plans()), stderr=True)
                self.assertEqual(code, leak_check.EXIT_USAGE, out)

    def test_a_file_version_of_an_unpushed_commit_is_allowed_too_and_a_message_is_not(self) -> None:
        crate = self.crate(self.three(), ("data/a.txt", "%s\n" % self.OS_NAME))
        git(crate, "add", ".")
        git(crate, "commit", "-qm", "data")
        write(crate / "data/a.txt", "gone\n")
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        git(crate, "commit", "-qam", "drop %s" % self.OS_NAME)
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn(": plan label %r" % self.OS_NAME, out)


class ExemptionsElsewhere(Base):
    """A checkout without its own private folder takes the file of the repository it is a checkout of."""

    def setUp(self) -> None:
        super().setUp()
        patcher = __import__("unittest.mock").mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("AGENTS_PROJECT_ROOT", None)

    def main_checkout(self) -> Path:
        crate = self.repo((".gitignore", NOTES + "\n"), ("src/lib.rs", "// %s\n" % PHASE))
        git(crate, "add", ".")
        git(crate, "commit", "-q", "-m", "init")
        write(crate / NOTES / leak_check.EXEMPTIONS_NAME, 'exempt = ["\'Phase N\'"]\n')
        return crate

    def test_a_worktree_takes_the_main_checkouts_exemptions(self) -> None:
        tree = self.root / "tree"
        git(self.main_checkout(), "worktree", "add", "-q", "--detach", str(tree))
        code, out = self.scan(tree)
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_the_project_root_counts_for_a_clone_of_it_only(self) -> None:
        crate = self.main_checkout()
        clone = self.root / "clone"
        git(self.root, "clone", "-q", str(crate), str(clone))
        os.environ["AGENTS_PROJECT_ROOT"] = str(crate)
        code, out = self.scan(clone)
        self.assertEqual(code, leak_check.EXIT_OK, out)
        other = self.repo(("src/lib.rs", "// %s\n" % PHASE), name="other")
        code, out = self.scan(other)
        self.assertEqual(code, leak_check.EXIT_HITS, out)


class BarePlanNames(Base):
    def test_a_plan_cited_without_its_suffix_is_a_hit(self) -> None:
        write(self.root / NOTES / "plans/completed/interpolation_engine.md", "x\n")
        crate = self.repo(("src/a.py", "# see `interpolation_engine`, or x/interpolation_engine\n"),
                          ("src/b.py", "import interpolation_engine.py_like, my_interpolation_engine_v2\n"))
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/a.py:1: plan basename 'interpolation_engine'", out)
        self.assertNotIn("src/b.py", out)

    def test_private_process_phrases_are_hits(self) -> None:
        crate = self.repo(("a.py", "# %s Q4\n" % "Design"), ("b.py", "# as the %s plan says\n" % "parent"),
                          ("c.py", "# left to the %s\n" % ("sub-" + "plan")))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        for name in ("a.py", "b.py", "c.py"):
            self.assertIn("%s:1: plan label" % name, out)


class UnpushedHistory(Base):
    def fixed_on_top(self) -> Path:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        git(crate, "add", ".")
        git(crate, "commit", "-q", "-m", "init")
        git(crate, "remote", "add", "origin", "https://example.invalid/x.git")
        git(crate, "update-ref", "refs/remotes/origin/main", "HEAD")
        for text in ("// built on %s\n" % INFRA_HIT, "// clean again\n"):
            write(crate / "src/lib.rs", text)
            git(crate, "commit", "-q", "-am", "change")
        return crate

    def test_a_leak_fixed_by_a_later_commit_is_still_a_hit(self) -> None:
        crate = self.fixed_on_top()
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("src/lib.rs:1: internal infra [%s]" % INFRA_ID, out)
        self.assertIn("commit ", out)

    def test_pushed_history_is_left_alone(self) -> None:
        crate = self.fixed_on_top()
        git(crate, "update-ref", "refs/remotes/origin/main", "HEAD")
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_the_installed_pre_push_hook_checks_the_branch_being_pushed(self) -> None:
        crate = self.fixed_on_top()
        git(crate, "branch", "side")
        git(crate, "reset", "-q", "--hard", "refs/remotes/origin/main")
        self.assertEqual(run(str(crate), "--install-hook", "pre-push")[0], leak_check.EXIT_OK)
        hook = (crate / ".git" / "hooks" / "pre-push").read_text(encoding="utf-8")
        self.assertIn("--pushed", hook)
        sha = subprocess.run(["git", "-C", str(crate), "rev-parse", "side"], capture_output=True,
                             text=True, env=GIT_ENV).stdout.strip()
        line = "refs/heads/side %s refs/heads/side %s\n" % (sha, "0" * 40)
        with __import__("unittest.mock").mock.patch.object(sys, "stdin", io.StringIO(line)):
            code, out = self.scan(crate, "--pushed")
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn(INFRA_ID, out)


class PlanNamesThatAreNotCitations(Base):
    def test_a_name_the_repository_defines_counts_only_with_md(self) -> None:
        write(self.root / NOTES / "plans/completed/local_additions.md", "x\n")
        write(self.root / NOTES / "plans/completed/merge_gate.md", "x\n")
        crate = self.repo(("src/a.py", "def local_additions(scope):\n    return local_additions\n"),
                          ("src/merge_gate.py", "x = 1\n"), ("docs.md", "`local_additions` and merge_gate\n"))
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        write(crate / "docs.md", "as local_additions.md says\n")
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_a_package_folder_names_its_code_in_either_spelling(self) -> None:
        write(self.root / NOTES / "plans/completed/wide_bridge.md", "x\n")
        crate = self.repo(("crates/wide-bridge/README.md", "`wide_bridge` re-exports it\n"),)
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        write(crate / "docs.md", "see wide_bridge.md\n")
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_a_definition_under_the_repositorys_name_is_its_own(self) -> None:
        write(self.root / NOTES / "plans/completed/schema_check.md", "x\n")
        text = ("t.rs", 'fn all() { run("schema_check") }\n')
        crate = self.repo(("src/lib.rs", "\n"), text)
        named = crate.name.replace("-", "_")
        write(crate / "src/lib.rs", 'pub extern "C" fn %s_schema_check() {}\n' % named)
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        write(crate / "src/lib.rs", 'pub extern "C" fn other_schema_check() {}\n')
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_HITS, out)

    def test_a_package_a_lock_file_names_is_no_plan(self) -> None:
        write(self.root / NOTES / "plans/completed/wide_bridge.md", "x\n")
        crate = self.repo(("Cargo.lock", '[[package]]\nname = "wide-bridge"\n'), ("src/a.rs", "use wide_bridge::Span;\n"))
        code, out = run(str(crate))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        write(crate / "docs.md", "see wide_bridge.md\n")
        self.assertEqual(run(str(crate))[0], leak_check.EXIT_HITS)

    def test_a_comment_or_a_longer_package_does_not_make_the_name_public(self) -> None:
        write(self.root / NOTES / "plans/completed/wide_bridge.md", "x\n")
        for text in ("# as wide_bridge says\n", 'name = "wide-bridge-sys"\n'):
            with self.subTest(text=text):
                crate = self.repo(("Cargo.lock", text), ("src/a.rs", "// wide_bridge step two\n"))
                self.assertEqual(run(str(crate))[0], leak_check.EXIT_HITS)

    def test_a_field_is_the_codes_own_name_and_a_comment_is_not(self) -> None:
        write(self.root / NOTES / "plans/completed/open_shift.md", "x\n")
        for text, want in (("struct T {\n    pub(crate) open_shift: u8,\n}\n", leak_check.EXIT_OK),
                           ("// open_shift: the second step\n", leak_check.EXIT_HITS)):
            with self.subTest(text=text):
                crate = self.repo(("src/a.rs", text), ("src/b.rs", 'const Q: &str = "open_shift";\n'))
                self.assertEqual(run(str(crate))[0], want)

    def test_public_names_let_only_the_bare_name_through(self) -> None:
        write(self.root / NOTES / "plans/completed/vendor_engine.md", "x\n")
        crate = self.repo(("CHANGELOG.md", "The service `vendor_engine` keeps its name.\n"),)
        self.assertEqual(run(str(crate))[0], leak_check.EXIT_HITS)
        write(crate / NOTES / "leak-check.toml", 'public_names = ["vendor_engine"]\n')
        code, out = run(str(crate), "--plans", str(self.root / NOTES / "plans"))
        self.assertEqual(code, leak_check.EXIT_OK, out)
        write(crate / "docs.md", "see vendor_engine.md\n")
        self.assertEqual(run(str(crate), "--plans", str(self.root / NOTES / "plans"))[0], leak_check.EXIT_HITS)

    def test_a_planning_tools_own_words_are_not_hits(self) -> None:
        sub_plan = "sub-" + "plan"
        crate = self.repo(("a.md", "For a %s, its %s plan comes first. Write `%s Q1`, or %s Q1 \u2026\n"
                           % (sub_plan, "parent", "Design", "Design")))
        code, out = self.scan(crate)
        self.assertEqual(code, leak_check.EXIT_OK, out)


class Gate(Base):
    def test_gate_fails_a_verdict_with_a_class_that_did_not_run(self) -> None:
        crate = self.repo(("src/lib.rs", "// nothing private here\n"))
        code, out = self.scan(crate)  # no plan basenames: INCOMPLETE, advisory
        self.assertEqual(code, leak_check.EXIT_OK, out)
        code, out = self.scan(crate, "--gate")
        self.assertEqual(code, leak_check.EXIT_HITS, out)
        self.assertIn("FAIL", out.strip().splitlines()[-1])
        self.assertIn("gate", out.strip().splitlines()[-1])

    def test_gate_passes_a_complete_clean_scan(self) -> None:
        write(self.root / NOTES / "plans/remote_engine.md", "x\n")
        crate = self.repo(("src/lib.rs", "// nothing private here\n"))
        code, out = run(str(crate), "--gate")
        self.assertEqual(code, leak_check.EXIT_OK, out)

    def test_install_hook_writes_a_pre_push_hook_that_runs_the_gate(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        code, out = run(str(crate), "--install-hook", "pre-push")
        self.assertEqual(code, leak_check.EXIT_OK, out)
        hook = crate / ".git" / "hooks" / "pre-push"
        text = hook.read_text(encoding="utf-8")
        self.assertIn("--gate", text)
        self.assertIn("AGENTS_LEAK_CHECK_GATE", text)
        self.assertNotIn("\r", text)
        # Running it again replaces its own hook.
        self.assertEqual(run(str(crate), "--install-hook", "pre-push")[0], leak_check.EXIT_OK)

    def test_install_hook_never_overwrites_a_hook_it_did_not_write(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        hook = crate / ".git" / "hooks" / "pre-commit"
        write(hook, "#!/bin/sh\necho mine\n")
        code, out = run(str(crate), "--install-hook", "pre-commit", stderr=True)
        self.assertEqual(code, leak_check.EXIT_USAGE, out)
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")

    def test_install_hook_names_only_git_hooks_it_supports(self) -> None:
        crate = self.repo(("src/lib.rs", "// clean\n"))
        self.assertEqual(run(str(crate), "--install-hook", "post-merge", stderr=True)[0],
                         leak_check.EXIT_USAGE)
