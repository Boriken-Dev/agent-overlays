"""The gate: the checks a branch passes before it is merged, run on the machine and in a Linux distribution.

`gate run` runs the project's steps, `gate wsl` the Linux leg, `gate merge` fast-forwards a branch into main,
runs both and pushes through `repo-guard`. The steps are the project's: `[gate] steps` and `[gate] wsl_steps` of
`<project>/.agents/agent-tools.toml`; the lock and the Linux distribution are the machine's.

Standard library only.
"""

from __future__ import annotations

import contextlib
import datetime
import glob
import io
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

import _affected as aff
import _select
import _slots
import agent_tools as at

DEFAULT_REMOTE = "origin"
DEFAULT_MAIN = "main"
DEFAULT_WSL_JOBS = 4
DEFAULT_WSL_TARGET_MAX_GB = 40
DEFAULT_WSL_HOME = "~"


class GateError(Exception):
    """Something the gate refuses to start or finish; the message is the whole report."""


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if check and done.returncode:
        raise GateError(f"git {' '.join(args)}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.strip()


def unfinished(repo: Path) -> str | None:
    """Why a tree is not a branch's tip: mid-rebase, mid-pick or with unmerged paths."""
    gitdir = git(repo, "rev-parse", "--absolute-git-dir")
    for marker, what in (("rebase-merge", "a rebase"), ("rebase-apply", "a rebase"), ("MERGE_HEAD", "a merge"),
                         ("CHERRY_PICK_HEAD", "a cherry-pick")):
        if (Path(gitdir) / marker).exists():
            return f"in the middle of {what}"
    if git(repo, "diff", "--name-only", "--diff-filter=U"):
        return "holding unmerged paths"
    return None


# --- globs and changed paths ---------------------------------------------------------------------------------


def glob_regex(pattern: str) -> re.Pattern:
    """`**` crosses directories, `*` and `?` do not; a trailing `/` means everything below it."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def compare_rev(repo: Path, config: at.Config, base: str | None = None) -> tuple[str, bool] | None:
    """(the revision changed paths are taken against, whether the working tree counts), or None when there is no
    such ref. `[gate] changes` is `tip` (the default: REMOTE/MAIN against HEAD) or `branch` (the merge base of
    REMOTE/MAIN and HEAD against the working tree, and the untracked files): a branch in progress is gated as it
    stands."""
    remote = config.get("repo_guard", "remote", DEFAULT_REMOTE)
    main = config.get("repo_guard", "main", DEFAULT_MAIN)
    ref = base or f"{remote}/{main}"
    if config.get("gate", "changes", "tip") == "branch":
        done = subprocess.run(["git", "-C", str(repo), "merge-base", ref, "HEAD"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        return (done.stdout.strip(), True) if done.returncode == 0 and done.stdout.strip() else None
    done = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", ref + "^{commit}"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (ref, False) if done.returncode == 0 else None


def changed_paths(repo: Path, config: at.Config, base: str | None = None) -> list[str] | None:
    """Paths differing from REMOTE/MAIN (or `base`), or None when that ref does not exist (every step then runs)."""
    found = compare_rev(repo, config, base)
    if found is None:
        return None
    rev, working = found
    args = ["diff", "--name-only", rev] if working else ["diff", "--name-only", rev, "HEAD"]
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if done.returncode:
        return None
    names = {line for line in done.stdout.splitlines() if line}
    if working:
        names |= set(git(repo, "ls-files", "-o", "--exclude-standard").splitlines())
    return sorted(names)


def changed_lines(repo: Path, config: at.Config, base: str | None, paths: list[str]) -> list[str]:
    """The added and removed lines of `paths` (and every line of an untracked one), without their `+`/`-`."""
    found = compare_rev(repo, config, base)
    if found is None or not paths:
        return []
    rev, working = found
    existing = [p for p in paths if (repo / p).exists()]
    out: list[str] = []
    if existing:
        args = ["diff", "-U0", rev] + ([] if working else ["HEAD"]) + ["--", *existing]
        for line in git(repo, *args, check=False).splitlines():
            if line[:1] in "+-" and line[:3] not in ("+++", "---"):
                out.append(line[1:])
    untracked = set(git(repo, "ls-files", "-o", "--exclude-standard").splitlines()) if working else set()
    for path in existing:
        if path in untracked:
            out += (repo / path).read_text(encoding="utf-8", errors="replace").splitlines()
    return out


def path_hits(patterns: list[str], paths: list[str]) -> list[str]:
    """The `paths` a list of globs selects: each matches one glob and no `!` glob. A `re:REGEX` entry is a regular
    expression searched in the path."""
    def matcher(pattern: str) -> Callable[[str], bool]:
        if pattern.startswith("re:"):
            return re.compile(pattern[3:]).search
        return glob_regex(pattern).match

    include = [matcher(p) for p in patterns if not p.startswith("!")]
    exclude = [matcher(p[1:]) for p in patterns if p.startswith("!")]
    return [x for x in paths if (not include or any(m(x) for m in include)) and not any(m(x) for m in exclude)]


def wanted(step: dict[str, Any], changed: list[str] | None, lines: Callable[[list[str]], list[str]] | None = None) -> bool:
    """Whether a step runs for the changed paths. `when` globs (`!glob` excludes); `when_lines` regexes over the
    changed lines of the paths `when_lines_in` selects (default: every changed path). Either one is enough."""
    patterns, regexes = step.get("when") or [], step.get("when_lines") or []
    if (not patterns and not regexes) or changed is None:
        return True
    if patterns and path_hits(patterns, changed):
        return True
    if regexes and lines is not None:
        scope = path_hits(step.get("when_lines_in") or [], changed) if step.get("when_lines_in") else changed
        compiled = [re.compile(r) for r in regexes]
        return any(rx.search(line) for line in lines(scope) for rx in compiled)
    return False


# --- affected packages --------------------------------------------------------------------------------------


def workspace(step: dict[str, Any], worktree: Path, cache: dict[str, Any]) -> tuple[list["aff.Package"], str]:
    """The packages of the step's workspace (`cargo metadata`, cached) and the workspace's folder under the top level."""
    cwd = worktree / step["cwd"] if step.get("cwd") else worktree
    key = str(cwd)
    if key not in cache:
        try:
            meta = aff.load_metadata(cwd)
        except OSError as error:
            raise aff.AffectedError(f"cargo is not available: {error}") from error
        top = Path(git(worktree, "rev-parse", "--show-toplevel"))
        cache[key] = (aff.packages_from_metadata(meta, top), aff.workspace_root_rel(meta, top))
    return cache[key]


def slow_list(step: dict[str, Any], config: at.Config | None) -> "_select.Slow | None":
    """The step's `slow_file`: absolute, or relative to the folder that holds `.agents/`."""
    name = step.get("slow_file")
    if not name:
        return None
    path = Path(os.path.expandvars(os.path.expanduser(name)))
    if not path.is_absolute():
        base = config.project_path.parent.parent if config is not None and config.project_path else Path(".")
        path = base / path
    if not path.is_file():
        raise GateError(f"step {step['name']}: slow_file {path} does not exist")
    return _select.Slow.read(path)


def affected_selection(step: dict[str, Any], worktree: Path, changed: list[str] | None, cache: dict[str, Any],
                       config: at.Config | None = None) -> tuple["aff.Selection", list[str], list[str]]:
    """(the selection, the `--skip` filters of the `slow` entries, the report notes about them) for a step."""
    packages, root_rel = workspace(step, worktree, cache)
    regexes = [glob_regex(p) for p in aff.full_patterns(root_rel, step.get("full_when") or [])]
    excluded: set[str] = set()
    if step.get("affected"):
        _, excluded = aff.split_excluded(aff.cargo_argv(step["run"]))
    owners = [(o["path"], o["package"]) for o in (config.get("gate", "owners", []) if config is not None else [])]
    known = {p.name for p in packages}
    for _, owner in owners:
        if owner not in known:
            raise aff.AffectedError(f"[gate] owners names {owner}, which is not a workspace package")
    selection = aff.select(packages, changed, lambda path: any(rx.match(path) for rx in regexes), excluded, owners)
    skips, notes = aff.slow_skips(step.get("slow") or [], known, selection)
    return selection, skips, notes


def log_folder(out: Path) -> Path:
    """`out`, made again with its parents when it is gone: a clean-up of the temporary directory can take it while
    a run waits or works."""
    if not out.is_dir():
        out.mkdir(parents=True, exist_ok=True)
        _slots._say(f"gate: the log folder was gone; made {out}")
    return out


def plan_affected(step: dict[str, Any], worktree: Path, changed: list[str] | None, *, full: bool,
                  cache: dict[str, Any], out: Path, say: Callable[[str], None], label: str | None = None,
                  config: at.Config | None = None) -> list[dict[str, Any]]:
    """The steps to run for `step`: none when no package is affected, several when `by_rust_version` groups the
    packages by toolchain. A step without `affected` (or under `--full`) is returned as it is, unless it has
    `when_affected`: it then runs only when one of those packages is affected (`*`: any). The choice and its reasons
    are said and written to `OUT/NAME.affected`."""
    wait = step.get("when_affected")
    if full or not (step.get("affected") or wait):
        return [step]
    try:
        selection, skips, notes = affected_selection(step, worktree, changed, cache, config)
        packages = workspace(step, worktree, cache)[0]
        if not step.get("affected"):
            reached = selection.full or (bool(selection.packages) if "*" in wait else bool(set(wait) & set(selection.packages)))
            line = f"AFFECTED {label or step['name']}: {'runs' if reached else 'skipped'} (needs {', '.join(wait)})"
            say(line)
            (log_folder(out) / f"{step['name']}.affected").write_text(line + "\n", encoding="utf-8", newline="")
            return [step] if reached else []
        slow = slow_list(step, config)
        if slow is not None:
            skips = skips + slow.rust
        names = [p.name for p in packages if p.name not in aff.split_excluded(aff.cargo_argv(step["run"]))[1]] \
            if selection.full else selection.packages
        planned = [step]
        if names and step.get("by_rust_version"):
            planned = []
            for toolchain, group in aff.toolchain_groups(packages, names, installed_toolchains()):
                run = [t.replace("{toolchain}", toolchain) for t in aff.cargo_argv(step["run"])]
                planned.append({**step, "name": f"{step['name']}_{toolchain}", "run": aff.rewrite(run, group, skips)})
        elif names:
            if selection.full and not skips:
                planned = [step]
            elif selection.full:
                planned = [{**step, "run": aff.add_skips(aff.cargo_argv(step["run"]), skips)}]
            else:
                planned = [{**step, "run": aff.rewrite(aff.cargo_argv(step["run"]), names, skips)}]
    except aff.AffectedError as error:
        raise GateError(f"step {step['name']}: {error}") from error
    args = [x for n in selection.packages for x in ("-p", n)]
    lines = aff.report(label or step["name"], selection, notes, args)
    for line in lines:
        say(line)
    (log_folder(out) / f"{step['name']}.affected").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    return [] if not selection.full and not selection.packages else planned


def installed_toolchains() -> list[str]:
    """The names `rustup toolchain list` prints; none when rustup is not there."""
    try:
        done = subprocess.run(["rustup", "toolchain", "list"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
    except OSError:
        return []
    return [line.split()[0] for line in done.stdout.splitlines() if line.strip()]


def plan_step(step: dict[str, Any], worktree: Path, config: at.Config, changed: list[str] | None, base: str | None, *,
              full: bool, cache: dict[str, Any], out: Path, say: Callable[[str], None], label: str | None = None,
              ) -> list[dict[str, Any]]:
    """What to run for `step`: [] with a `SKIP` line when no changed path or line wants it, no test file or no
    package is reached; else the concrete steps (`select` files, `affected` packages)."""
    name = label or step["name"]
    if not full and not wanted(step, changed, lambda paths: changed_lines(worktree, config, base, paths)):
        say(f"SKIP {name} (no changed path or line asks for it)")
        return []
    if step.get("select"):
        why: list[str] = []
        top = Path(git(worktree, "rev-parse", "--show-toplevel"))
        try:
            slow = slow_list(step, config)
            found = _select.expand(step, top, changed or [], slow, why, full=full or changed is None)
        except aff.AffectedError as error:
            raise GateError(f"step {step['name']}: {error}") from error
        (log_folder(out) / f"{step['name']}.select").write_text("".join(w + "\n" for w in why), encoding="utf-8",
                                                               newline="")
        if not found:
            say(f"SKIP {name} (no test file is reached)")
        return found
    planned = plan_affected(step, worktree, changed, full=full, cache=cache, out=out, say=say, label=label,
                            config=config)
    if not planned:
        say(f"SKIP {name} (no workspace package is affected)")
    return planned


# --- running one step ----------------------------------------------------------------------------------------


def argv_of(run: Any, worktree: Path) -> list[str]:
    parts = list(run) if isinstance(run, list) else shlex.split(run)
    # Forward slashes, as {test_dir}: a `sh -c` script re-reads the path, and a backslash there is an escape.
    return [part.replace("{worktree}", worktree.as_posix()) for part in parts]


def summarized(argv: list[str], log: Path, cwd: Path, env: dict[str, str]) -> tuple[int, str]:
    """Run `argv` through `summarize-run`: (exit code, its verdict text). The full output goes to `log`."""
    from duho import parse  # the command is duho's, as everywhere in this overlay
    module = _summarize_module()
    saved_cwd, saved_env = os.getcwd(), dict(os.environ)
    out = io.StringIO()
    try:
        os.chdir(cwd)
        os.environ.update(env)
        with contextlib.redirect_stdout(out):
            command = parse(module.SummarizeRun, ["--output", str(log), "--", *argv])
            write = command._write_log

            def write_log(cmd: list[str], output: str) -> Path:
                log_folder(log.parent)  # the step may have outlived it
                return write(cmd, output)

            command._write_log = write_log
            code = command()
    finally:
        os.chdir(saved_cwd)
        os.environ.clear()
        os.environ.update(saved_env)
    return code, out.getvalue()


_SUMMARIZE: Any = None


def _summarize_module() -> Any:
    global _SUMMARIZE
    if _SUMMARIZE is None:
        import importlib.util
        path = Path(__file__).resolve().parents[2] / "skills" / "summarize-run" / "summarize_run.py"
        spec = importlib.util.spec_from_file_location("gate_summarize_run", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # duho resolves field annotations through sys.modules
        spec.loader.exec_module(module)
        _SUMMARIZE = module
    return _SUMMARIZE


def run_step(step: dict[str, Any], worktree: Path, out: Path, slot: "_slots.Slot | None",
             slot_options: dict[str, Any]) -> bool:
    name = step["name"]
    cwd = worktree / step["cwd"] if step.get("cwd") else worktree
    env = {key: value.replace("{worktree}", worktree.as_posix()) for key, value in (step.get("env") or {}).items()}
    argv = argv_of(step["run"], worktree)
    log = log_folder(out) / f"{name}.log"
    held = slot is not None
    finished = threading.Event()
    watcher = None
    if held:
        target = env.get("CARGO_TARGET_DIR") or os.environ.get("CARGO_TARGET_DIR")
        builds = slot.acquire(disk=cwd / target if target else cwd,
                              **{k: v for k, v in slot_options.items() if k in ("limit", "max_wait", "every")})
        # The gate waited its turn once; its later steps, and the builds they start, go to the front.
        slot.front = True
        env[_slots.FRONT_VARIABLE] = "1"
        watcher = threading.Thread(target=slot.settle, args=(len(builds), finished), daemon=True,
                                   kwargs={k: v for k, v in slot_options.items() if k in ("seconds", "poll")})
        watcher.start()
    try:
        code, verdict = summarized(argv, log, cwd, env)
    finally:
        finished.set()
        if watcher is not None:
            watcher.join()
    (log_folder(out) / f"{name}.verdict").write_text(verdict, encoding="utf-8", newline="")
    return code == 0


# --- gate run ------------------------------------------------------------------------------------------------


class NoLock:
    """The lock of a caller that already holds the gate lock (`--no-lock`): taking and releasing it do nothing."""

    held = True

    def acquire(self, max_wait: float | None = None) -> None:
        pass

    def release(self) -> None:
        pass


def lock_for(config: at.Config, label: str, every: float) -> _slots.GateLock:
    return _slots.GateLock(_slots.lock_path(config), label, every=every)


def default_out(worktree: Path) -> Path:
    path = Path(tempfile.gettempdir()) / f"gate_{worktree.name}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def forget_results(out: Path, steps: list[dict[str, Any]], configured: list[dict[str, Any]], prefix: str = "",
                   suffixes: tuple[str, ...] = (".verdict", ".log")) -> None:
    """Remove what an earlier run left in `out` for these steps: an old verdict must never be read as this run's.
    A step with `select` or `by_rust_version` also writes `NAME_*` files; those of another step are kept."""
    others = {s["name"] for s in configured} - {s["name"] for s in steps}
    for step in steps:
        name = step["name"]
        for suffix in suffixes:
            (out / f"{prefix}{name}{suffix}").unlink(missing_ok=True)
            if not (step.get("select") or step.get("by_rust_version")):
                continue
            for path in out.glob(glob.escape(f"{prefix}{name}_") + "*" + suffix):
                stem = path.name[len(prefix):-len(suffix)]
                if not any(len(o) > len(name) and (stem == o or stem.startswith(o + "_")) for o in others):
                    path.unlink(missing_ok=True)


def forget_wsl_results(out: Path, config: at.Config) -> None:
    steps = config.get("gate", "wsl_steps", [])
    (out / "wsl.verdict").unlink(missing_ok=True)
    forget_results(out, steps, steps, prefix="wsl_", suffixes=(".log",))


def step_list(config: at.Config, key: str, only: list[str]) -> list[dict[str, Any]]:
    steps = config.get("gate", key, [])
    if only:
        known = {s["name"] for s in steps}
        unknown = [n for n in only if n not in known]
        if unknown:
            raise GateError(f"no step named {', '.join(unknown)} in [gate] {key} (known: {', '.join(sorted(known))})")
        steps = [s for s in steps if s["name"] in only]
    return steps


#: How far back the audit at the end of `gate run` looks.
AUDIT_DAYS = 7


def audit_step(worktree: Path, out: Path, say: Callable[[str], None]) -> None:
    """Run the records audit on the worktree's project and say `WARN audit` when it finds something; never fails."""
    try:
        import _audit

        common = git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
        project = Path(common).parent if common and Path(common).name == ".git" else worktree
        since = datetime.date.today() - datetime.timedelta(days=AUDIT_DAYS)
        problems = _audit.audit([project], since)
        if problems:
            log = log_folder(out) / "audit.verdict"
            log.write_text("".join(p.line() + "\n" for p in problems), encoding="utf-8", newline="\n")
            say(f"WARN audit: {len(problems)} problem(s), see {log}")
    except Exception as error:  # a report must not fail the gate
        say(f"WARN audit: could not run: {error}")


def run_gate(worktree: Path, *, only: list[str] | None = None, out: Path | None = None, fail_fast: bool = False,
             lock: _slots.GateLock | None = None, lock_every: float = _slots.DEFAULT_LOCK_EVERY,
             slot_options: dict[str, Any] | None = None, say: Callable[[str], None] = print,
             slot: "_slots.Slot | None" = None, full: bool = False, base: str | None = None,
             plan_only: bool = False) -> bool:
    """Run the project's steps in `worktree`; True when none failed. Prints `PASS name`, `FAIL name` or
    `SKIP name` per step. Takes the gate lock unless the caller already holds it. `full` ignores `affected`. `base`
    is the ref the changes are taken against (default REMOTE/MAIN). `plan_only` runs nothing and takes no lock: it
    prints `PLAN name: command` for each step that would run, and the `SKIP`s."""
    worktree = worktree.resolve()
    config = at.load(worktree)
    steps = step_list(config, "steps", only or [])
    if not config.get("gate", "steps"):
        raise GateError(f"{config.where('gate', 'steps')}: [gate] steps is required")
    out = (out or default_out(worktree))
    out.mkdir(parents=True, exist_ok=True)
    _slots._say(f"gate: logs in {out}")
    if not plan_only:
        # Before the tree is checked and the lock waited for: a run that is refused or still queued has passed nothing.
        forget_results(out, steps, config.get("gate", "steps"))
        if not only:
            (out / "audit.verdict").unlink(missing_ok=True)
    problem = unfinished(worktree)
    if problem:
        raise GateError(f"{worktree} is {problem}: refusing to pass a partial tree")
    changed = changed_paths(worktree, config, base)
    own_lock = lock is None and not plan_only
    lock = lock or (None if plan_only else lock_for(config, worktree.name, lock_every))
    if own_lock:
        lock.acquire()
    slot = slot or (None if plan_only else _slots.Slot(_slots.SlotConfig.from_config(config)))
    ok = True
    cache: dict[str, Any] = {}
    try:
        for step in steps:
            for planned in plan_step(step, worktree, config, changed, base, full=full, cache=cache, out=out, say=say):
                if plan_only:
                    say(f"PLAN {planned['name']}: {shlex.join(argv_of(planned['run'], worktree))}")
                    continue
                passed = run_step(planned, worktree, out, slot if step.get("slot") else None, slot_options or {})
                say(f"{'PASS' if passed else 'FAIL'} {planned['name']}" + ("" if passed else f"  (see {out / (planned['name'] + '.verdict')})"))
                if not passed:
                    ok = False
                    if fail_fast:
                        break
            if not ok and fail_fast:
                break
        if not only and not plan_only:
            audit_step(worktree, out, say)
    finally:
        if not plan_only:
            for name in config.get("gate", "restore", []):
                git(worktree, "checkout", "--", name, check=False)
        if own_lock:
            lock.release()
    say(f"logs: {out}")
    return ok


# --- gate wsl ------------------------------------------------------------------------------------------------


def wsl_path(path: Path) -> str:
    """The path as the Linux side sees it: `C:\\x` is `/mnt/c/x` on Windows, unchanged elsewhere."""
    text = str(path.resolve())
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
    if os.name == "nt" and match:
        return f"/mnt/{match.group(1).lower()}/" + match.group(2).replace("\\", "/")
    return text.replace("\\", "/")


def wsl_prefix(config: at.Config) -> list[str]:
    """The argv that runs a command in the Linux distribution: `[wsl] exec`, else `wsl.exe -d DISTRO --`."""
    custom = config.get("wsl", "exec")
    if custom:
        return list(custom)
    return ["wsl.exe", "-d", config.require("wsl", "distro"), "--"]


def quote(text: str) -> str:
    return shlex.quote(text)


def wsl_script(config: at.Config, name: str, steps: list[dict[str, Any]], archive: str, out: str) -> str:
    """The bash script run in the distribution: unpack the archive, run each step, report `step=exit code`."""
    home = config.get("wsl", "home", DEFAULT_WSL_HOME)
    jobs = config.get("wsl", "jobs", DEFAULT_WSL_JOBS)
    cap = math.floor(config.get("wsl", "target_max_gb", DEFAULT_WSL_TARGET_MAX_GB))
    home_sh = '"$HOME"' + quote(home[1:]) if home.startswith("~") else quote(home)
    lines = [
        "#!/bin/bash",
        f"CLONE={home_sh}/gate_{name}",
        f"TARGET={home_sh}/gate_{name}-target",
        f"TREE={quote(out + '/wsl.tree')}",
        'BUILT="$TARGET.built-tree"',
        "trim() {",
        '  gb=$(du -s --block-size=1G "$TARGET" 2>/dev/null | cut -f1)',
        f'  if [ "${{gb:-0}}" -gt {cap} ]; then rm -rf "$TARGET"; rm -f "$BUILT"; echo "cleared target (${{gb}} GB)"; fi',
        "}",
        "trim",
        "trap trim EXIT",
        'rm -rf "$CLONE" && mkdir -p "$CLONE" && tar -xf - -C "$CLONE" < ' + quote(archive) + ' || { echo "unpack=1"; exit 1; }',
        # Cargo rebuilds what is older than a source, and `git archive` stamps the commit time, which can be older than
        # the last build. So each file gets the time of the run that first saw its content, recorded beside the target:
        # a change stays newer than every build made before it, whichever steps run.
        "refresh() (",
        "  set -o pipefail",
        '  cd "$CLONE" || exit 1',
        '  old="$BUILT"; [ -d "$TARGET" ] && [ -f "$old" ] || old=/dev/null',
        r"""  LC_ALL=C awk -v now="$(date -u +%Y-%m-%dT%H:%M:%SZ)" '""",
        r"""    FILENAME == ARGV[1] { if (FNR > 1) { i = index($0, "\t"); seen[substr($0, i + 1)] = substr($0, 1, i - 1) }; next }""",
        "    FNR == 1 { print; next }",
        r"""    { print (($0 in seen) ? seen[$0] : now) "\t" $0 }' "$old" "$TREE" > "$BUILT.new" || exit 1""",
        '  tail -n +2 "$BUILT.new" | cut -f1 | sort -u | while read -r stamp; do',
        r"""    tail -n +2 "$BUILT.new" | LC_ALL=C awk -v s="$stamp" 'index($0, s "\t") == 1' | cut -f3- | tr '\n' '\0' |""",
        '      xargs -0 touch -c -h -d "$stamp" -- || exit 1',
        "  done || exit 1",
        '  mv -f "$BUILT.new" "$BUILT"',
        ")",
        'refresh || { rm -f "$BUILT"; echo "refresh=1"; exit 1; }',
        'export CARGO_TARGET_DIR="$TARGET"',
        f"export CARGO_BUILD_JOBS={int(jobs)}",
        "failed=0",
    ]
    for step in steps:
        run = step["run"]
        command = shlex.join(run) if isinstance(run, list) else run
        chain = ['cd "$CLONE"/' + quote(step["cwd"]) if step.get("cwd") else 'cd "$CLONE"']
        chain += [f"export {key}={quote(value)}" for key, value in (step.get("env") or {}).items()]
        chain.append(command.replace("{worktree}", "$CLONE"))
        log = quote(f"{out}/wsl_{step['name']}.log")
        lines.append(f"( {' && '.join(chain)} ) > {log} 2>&1; rc=$?")
        lines.append(f'echo "{step["name"]}=$rc"; [ $rc -eq 0 ] || failed=1')
    lines += ['rm -rf "$CLONE"', "exit $failed", ""]
    return "\n".join(lines)


def run_wsl(worktree: Path, *, out: Path | None = None, lock: _slots.GateLock | None = None,
            lock_every: float = _slots.DEFAULT_LOCK_EVERY, slot: "_slots.Slot | None" = None,
            slot_options: dict[str, Any] | None = None, say: Callable[[str], None] = print,
            full: bool = False, base: str | None = None, plan_only: bool = False) -> bool:
    """The Linux leg. `full` ignores `affected`; a step with `when` or `when_lines` runs only for those changes (the
    Linux-specific ones). `plan_only` prints `PLAN wsl:name: command` and runs nothing."""
    worktree = worktree.resolve()
    config = at.load(worktree)
    all_steps = config.get("gate", "wsl_steps", [])
    if not all_steps:
        raise GateError(f"{config.where('gate', 'wsl_steps')}: [gate] wsl_steps is required")
    prefix = None if plan_only else wsl_prefix(config)
    out = out or default_out(worktree)
    out.mkdir(parents=True, exist_ok=True)
    if not plan_only:
        forget_wsl_results(out, config)
    problem = unfinished(worktree)
    if problem:
        raise GateError(f"{worktree} is {problem}: refusing to pass a partial tree")
    changed, cache, steps = changed_paths(worktree, config, base), {}, []
    for step in all_steps:
        steps += plan_step(step, worktree, config, changed, base, full=full, cache=cache, out=out, say=say,
                           label=f"wsl:{step['name']}")
    if plan_only:
        for step in steps:
            say(f"PLAN wsl:{step['name']}: {shlex.join(argv_of(step['run'], worktree))}")
        return True
    if not steps:
        return True
    own_lock = lock is None
    lock = lock or lock_for(config, f"{worktree.name}-wsl", lock_every)
    if own_lock:
        lock.acquire()
    slot = slot or _slots.Slot(_slots.SlotConfig.from_config(config))
    archive, tree = out / "src.tar", out / "wsl.tree"
    try:
        log_folder(out)
        commit = git(worktree, "rev-parse", "HEAD")
        git(worktree, "archive", "--format=tar", "-o", str(archive), commit)
        # The commit, then one line for each file and folder in it: "<mode> <type> <object>\t<path>".
        entries = subprocess.check_output(["git", "-C", str(worktree), "ls-tree", "-rtz", commit])
        tree.write_bytes(commit.encode("ascii") + b"\n" + b"".join(row + b"\n" for row in entries.split(b"\0") if row))
        script = out / "wsl.sh"
        script.write_text(wsl_script(config, worktree.name, steps, wsl_path(archive), wsl_path(out)),
                          encoding="utf-8", newline="")
        options = {k: v for k, v in (slot_options or {}).items() if k in ("limit", "max_wait", "every", "settle", "poll")}
        env = dict(os.environ, MSYS_NO_PATHCONV="1")
        with (out / "wsl.verdict").open("w", encoding="utf-8", newline="") as verdict:
            code = slot.run([*prefix, "bash", wsl_path(script)], env=env, stdout=verdict, stderr=subprocess.STDOUT,
                            **options)
        text = (out / "wsl.verdict").read_text(encoding="utf-8", errors="replace")
    finally:
        archive.unlink(missing_ok=True)
        tree.unlink(missing_ok=True)
        if own_lock:
            lock.release()
    results = dict(re.findall(r"^(\S+)=(\d+)$", text, re.MULTILINE))
    ok = code == 0
    for step in steps:
        passed = results.get(step["name"]) == "0"
        ok = ok and passed
        say(f"{'PASS' if passed else 'FAIL'} wsl:{step['name']}" + ("" if passed else f"  (see {out / ('wsl_' + step['name'] + '.log')})"))
    if "unpack=1" in text:
        say("FAIL wsl:unpack")
        ok = False
    if "refresh=1" in text:
        say("FAIL wsl:refresh")
        ok = False
    return ok


# --- gate merge ----------------------------------------------------------------------------------------------


def repo_guard_command() -> list[str]:
    found = shutil.which("repo-guard")
    if found:
        return [found]
    root = os.environ.get("RELEASE_OVERLAY_ROOT")
    script = Path(root) / "bin" / "repo_guard.py" if root else None
    if script and script.is_file():
        return [sys.executable, str(script)]
    raise GateError("repo-guard is not available: install the release overlay")


def merge_branch(repo: Path, branch: str, *, push: bool = True, out: Path | None = None,
                 lock_every: float = _slots.DEFAULT_LOCK_EVERY, slot_options: dict[str, Any] | None = None,
                 say: Callable[[str], None] = print, full: bool = False, guard_command: Callable[[], list[str]] = repo_guard_command) -> bool:
    """Fast-forward main to `branch`, run the gate and the Linux leg, and push through `repo-guard push`.
    Refuses a branch that is not ahead of main or whose commits carry agent attribution; on a failed check main
    stays advanced locally and the report says how to undo that."""
    repo = repo.resolve()
    config = at.load(repo)
    main = config.get("repo_guard", "main", DEFAULT_MAIN)
    current = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if current != main:
        raise GateError(f"{repo} is on {current}, not {main}")
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", main, branch]).returncode:
        raise GateError(f"{branch} is not a fast-forward of {main}: rebase it first")
    for sha in git(repo, "rev-list", f"{main}..{branch}").splitlines():
        found = config.check_message(git(repo, "show", "-s", "--format=%B", sha))
        if found:
            raise GateError(f"agent attribution in commit {sha[:10]}: " + "; ".join(found))
    before = git(repo, "rev-parse", main)
    git(repo, "merge", "-q", "--ff-only", branch)
    say(git(repo, "log", "--oneline", "-1"))
    # The Linux leg runs second: its verdict of an earlier run must not stand while the first one runs.
    forget_wsl_results(out or default_out(repo), config)
    lock = lock_for(config, f"{repo.name}-merge", lock_every)
    lock.acquire()
    try:
        ok = run_gate(repo, out=out, lock=lock, slot_options=slot_options, say=say, fail_fast=True, full=full)
        if ok and config.get("gate", "wsl_steps"):
            ok = run_wsl(repo, out=out, lock=lock, slot_options=slot_options, say=say, full=full)
    finally:
        lock.release()
    if not ok:
        say(f"not pushed: {main} is ahead locally; undo with `git reset --hard {before}`")
        return False
    if not push:
        say("checks passed; not pushed (--no-push)")
        return True
    done = subprocess.run([*guard_command(), "push", "-C", str(repo)])
    return done.returncode == 0


# --- gate affected -------------------------------------------------------------------------------------------


def affected_report(worktree: Path, step_name: str = "", *, args_only: bool = False,
                    say: Callable[[str], None] = print, base: str | None = None) -> None:
    """Say which packages a branch's changes reach, without running anything. With `step_name`, that step's
    `full_when` and `slow` apply (it may be in `steps` or `wsl_steps`). `args_only` prints just the cargo
    arguments: `-p a -p b`, `--workspace` for everything, nothing for no package (for scripts)."""
    worktree = worktree.resolve()
    config = at.load(worktree)
    step: dict[str, Any] = {"name": step_name or "workspace", "run": "cargo test --workspace"}
    if step_name:
        found = [s for key in ("steps", "wsl_steps") for s in config.get("gate", key, []) if s["name"] == step_name]
        if not found:
            raise GateError(f"no step named {step_name} in [gate] steps or wsl_steps")
        step = found[0]
    try:
        selection, skips, notes = affected_selection(step, worktree, changed_paths(worktree, config, base), {}, config)
    except aff.AffectedError as error:
        raise GateError(str(error)) from error
    args = [x for n in selection.packages for x in ("-p", n)]
    if args_only:
        text = "--workspace" if selection.full else " ".join(args)
        if skips and not selection.full and args:
            text += " -- " + " ".join(x for f in skips for x in ("--skip", f))
        if text:
            say(text)
        return
    for line in aff.report(step["name"], selection, notes, args):
        say(line)
