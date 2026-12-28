"""`gate` -- the checks a branch passes before it is merged.

    gate run      WORKTREE [--step NAME]... [--out DIR] [--fail-fast] [--full]
    gate wsl      WORKTREE [--out DIR] [--full]
    gate merge    BRANCH [-C DIR] [--no-push] [--out DIR] [--full]
    gate affected WORKTREE [--step NAME] [--args]
    gate lock     LABEL -- CMD...

`run` refuses a tree in the middle of a rebase, a merge or a cherry-pick, or with unmerged paths. It takes the
machine-wide gate lock (waiting for it), then runs each step of `[gate] steps` through `summarize-run`, each
under `build-slot` when the step says `slot = true`, and prints `PASS name`, `FAIL name` or `SKIP name`. A step with
`when` globs runs only when a changed path (against REMOTE/MAIN) matches one. The files in `[gate] restore` are
checked out again afterwards. Every step's full log and verdict go to `--out` (default: a `gate_NAME` directory
under the temporary directory), named on stderr when the run starts and made again, parents included, if a clean-up
removes it meanwhile. The verdict and log an earlier run left there for the steps about to run are removed
first, before the lock is waited for, so a missing file means "not run yet". Exit 1 when a step failed. A records audit
of the last 7 days follows the steps and only warns (`WARN audit`).

A cargo step with `affected = true` runs only the workspace packages the changes reach (`-p` for each, in place of
`--workspace`), and is `SKIP` when none is; `--full` ignores that. `affected` prints the same choice and its reasons.

`wsl` runs `[gate] wsl_steps` in a Linux distribution on a `git archive` of HEAD, with the target directory kept
between runs and cleared once it passes `[wsl] target_max_gb`. Each file is stamped with the time its content last
changed (now, for what differs from the last commit built, or everything when that is unknown), so cargo sees a change
that an older commit time would hide. Nothing is trimmed: the distribution is shared, and a
trim ends any chance of recovering what another session deleted by mistake.

`merge` refuses a branch that is not a fast-forward of main or whose commits carry agent attribution,
fast-forwards main, runs `run` and `wsl` under one lock, and pushes only through `repo-guard push`. After a failed
check main stays advanced locally and the output names the command that undoes it.

`lock` runs a command while holding the gate lock, waiting for it like the other gates.

The configuration is `<project>/.agents/agent-tools.toml` (`[gate]`, `[repo_guard]`) and
`~/.agents/agent-tools.local.toml` (`[gate] lock`, `[wsl]`, `[build_slot]`); see the engineering overlay's
kb/AGENT_TOOLS.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

from duho import Cli, Cmd, LoggingArgs

def _resolve_lib_dir() -> Path:
    import os
    for env_key in ("ENGINEERING_OVERLAY_ROOT", "AOS_OVERLAY_ROOT"):
        val = os.environ.get(env_key)
        if val and (Path(val) / "lib" / "python").is_dir():
            return Path(val) / "lib" / "python"
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "lib" / "python"
        if candidate.is_dir():
            return candidate
    return here.parents[2] / "lib" / "python"


_LIB = _resolve_lib_dir()
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import _gate  # noqa: E402
import _slots  # noqa: E402
import agent_tools  # noqa: E402


def _guarded(call):
    """The exit code of `call()`, a refusal or a configuration error reported on stderr."""
    try:
        return call()
    except (_gate.GateError, agent_tools.ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


class Gate(LoggingArgs, Cli):
    """Run a project's checks before a merge. If a linked worktree has no project file, use the main checkout's."""

    _parsername_ = "gate"

    class _Common(Cmd):
        out: str = ""
        "Where logs and verdicts go (default: gate_NAME under the temporary directory)."
        ("--out",)

        lock_every: float = _slots.DEFAULT_LOCK_EVERY
        "Seconds between looks for the gate lock while waiting."
        ("--lock-every",)

        limit: int = 0
        "build-slot limit for steps that take a slot (default: build-slot's own)."
        ("--limit",)

        max_wait: int = _slots.DEFAULT_MAX_WAIT
        "build-slot seconds to wait for a slot."
        ("--max-wait",)

        full: bool = False
        "Ignore `affected`: run every step on the whole workspace (a merge batch, a deploy, a release)."
        ("--full",)

        base: str = ""
        "The ref the changes are taken against (default REMOTE/MAIN)."
        ("--base",)

        plan: bool = False
        "Run nothing and take no lock: print what each step would run (`PLAN name: command`) and what it skips."
        ("--plan",)

        no_lock: bool = False
        "The caller already holds the gate lock (a script with its own): take none."
        ("--no-lock",)

        def slot_options(self) -> dict:
            options = {"max_wait": self.max_wait}
            if self.limit:
                options["limit"] = self.limit
            return options

    class Run(_Common):
        """Run the project's steps in a worktree."""

        _parsername_ = "run"

        worktree: Path = Path(".")
        "The worktree to check (default: the current directory)."
        ("worktree",)

        step: "list[str]" = []
        "Run only this step; repeat for several."
        ("--step",)

        fail_fast: bool = False
        "Stop at the first failed step."
        ("--fail-fast",)

        def __call__(self) -> int:
            return _guarded(lambda: 0 if _gate.run_gate(
                Path(self.worktree), only=list(self.step), out=Path(self.out) if self.out else None,
                fail_fast=self.fail_fast, lock_every=self.lock_every, slot_options=self.slot_options(),
                full=self.full, base=self.base or None, plan_only=self.plan,
                lock=_gate.NoLock() if self.no_lock else None) else 1)

    class Wsl(_Common):
        """Run wsl_steps on an archive of HEAD, refreshing changed source timestamps for the retained target."""

        _parsername_ = "wsl"

        worktree: Path = Path(".")
        "The worktree to check (default: the current directory)."
        ("worktree",)

        def __call__(self) -> int:
            return _guarded(lambda: 0 if _gate.run_wsl(
                Path(self.worktree), out=Path(self.out) if self.out else None, lock_every=self.lock_every,
                slot_options=self.slot_options(), full=self.full, base=self.base or None, plan_only=self.plan,
                lock=_gate.NoLock() if self.no_lock else None) else 1)

    class Merge(_Common):
        """Fast-forward main to a branch, run both legs, push through repo-guard."""

        _parsername_ = "merge"

        branch: str = ""
        "The branch to merge."
        ("branch",)

        repo: Path = Path(".")
        "The repository, on its main branch (default: the current directory)."
        ("-C",)

        no_push: bool = False
        "Run the checks and stop before pushing."
        ("--no-push",)

        def __call__(self) -> int:
            if not self.branch:
                print("error: a branch is required", file=sys.stderr)
                return 2
            return _guarded(lambda: 0 if _gate.merge_branch(
                Path(self.repo), self.branch, push=not self.no_push, out=Path(self.out) if self.out else None,
                lock_every=self.lock_every, slot_options=self.slot_options(), full=self.full) else 1)

    class Affected(Cmd):
        """Say which workspace packages the branch's changes reach, without running anything."""

        _parsername_ = "affected"

        worktree: Path = Path(".")
        "The worktree to look at (default: the current directory)."
        ("worktree",)

        step: str = ""
        "Apply this step's `full_when` and `slow` (a step of `steps` or `wsl_steps`)."
        ("--step",)

        args: bool = False
        "Print only the cargo arguments (`-p a -p b`, `--workspace` for all, nothing for none)."
        ("--args",)

        base: str = ""
        "The ref the changes are taken against (default REMOTE/MAIN)."
        ("--base",)

        def __call__(self) -> int:
            return _guarded(lambda: _gate.affected_report(Path(self.worktree), self.step, args_only=self.args,
                                                              base=self.base or None) or 0)

    class Lock(Cmd):
        """Run a command while holding the gate lock."""

        _parsername_ = "lock"

        label: str = ""
        "Who holds the lock, written to its holder file."
        ("label",)

        command: "list[str]" = []
        "The command, after a literal --."
        ("command",)

        lock_every: float = _slots.DEFAULT_LOCK_EVERY
        "Seconds between looks for the lock while waiting."
        ("--lock-every",)

        def __call__(self) -> int:
            import subprocess
            cmd = list(self.command) or list(getattr(self, "_passthrough_", None) or [])
            if cmd and cmd[0] == "--":
                cmd = cmd[1:]
            if not self.label or not cmd:
                print("error: gate lock LABEL -- CMD...", file=sys.stderr)
                return 2

            def hold() -> int:
                config = agent_tools.load(None)
                with _gate.lock_for(config, self.label, self.lock_every):
                    return subprocess.run(cmd).returncode
            return _guarded(hold)

    _subcommands_ = [Run, Wsl, Merge, Affected, Lock]


if __name__ == "__main__":
    from duho import main as _duho_main

    raise SystemExit(_duho_main(Gate))
