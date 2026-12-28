---
name: gate
description: Run a project pre-merge verification gate (`run`, `wsl`, `merge`, `lock`) under the machine gate lock.
---

# gate

Use `gate` (`skills/gate/gate.py`) to execute configured pre-merge steps on the host and in WSL under the shared gate lock.

## Running

```bash
$AGENTS_PYTHON -I $ENGINEERING_OVERLAY_ROOT/skills/gate/gate.py --help
```

When the overlay's `[scripts]` launcher is on `PATH`, invoke `gate` directly.

## Working with the lock

- **Holder names.** `gate run WORKTREE` writes the worktree directory's name into the lock's `holder` file,
  `gate wsl` writes `NAME-wsl`, and `gate merge` writes `REPO-merge`. Another session coordinating turns can wait for
  one of these names.
- **Separate takes.** `gate run` and `gate wsl` take the lock one after the other, so another caller can take it in
  between. `gate merge` runs both under one lock.
- **Holder pid.** The holder's pid belongs to the process that took the lock. A gate started from Python records a
  Windows pid. A shell script under Git Bash records an MSYS pid, which `tasklist` and `Get-Process` do not show.
  Look it up with Git Bash's `ps -ef` before calling a lock stale. Never remove a lock you do not hold.
- **A dead holder.** A waiting caller takes over a lock whose holder is no longer running (a killed gate) and says so;
  a pid reused by another process counts as gone, by its start time. The lock of a shell script is taken over by itself
  only off Windows: on Windows its MSYS pid cannot be judged, so the wait names it for you to check.
- **Waiting in the background.** `gate` waits in the foreground and nothing tells a caller when a detached gate
  ends. An agent that starts one in the background arms something that wakes it: the task's own completion notice,
  or a watcher that stays silent until the lock is taken or a `PASS`/`FAIL` line appears. A watcher that reports
  "still queued" every few seconds wastes the caller's turns.
- **Rerunning one step.** `gate run WORKTREE --step NAME` reruns just that step, for example the tests after a known
  flake.
- **Rust test steps.** `cargo test` stops at the first test binary that fails, so one known flake hides every later
  binary and forces a whole rerun. Use `cargo test --workspace --no-fail-fast` in a project's `[gate]` test step,
  then rerun only the binary that flaked.
- **Project configuration.** If a linked worktree has no `.agents/agent-tools.toml`, the gate uses the main
  checkout's file and reports its path on stderr.

## Affected tests

A branch's gate runs only the tests it can change. Give a cargo step `affected = true` in `[gate]` and `gate run` and
`gate wsl` test only the workspace packages whose files changed against REMOTE/MAIN plus every package that depends on
them, transitively: `--workspace` becomes `-p NAME` for each. The step prints the package list and which file or
dependency put each one there, and is `SKIP` when none is reached. A change to `Cargo.toml`, `Cargo.lock`, the toolchain
files, `.cargo/` or a path in the step's `full_when` runs the whole workspace.

- **Slow tests.** `slow = [{ package = "x", skip = ["live_", "load_"] }]` on a `cargo test` step passes each filter
  as `--skip` after `--` and so leaves those tests out unless package `x` itself changed (not only a dependency of it).
  Name long live, load and timing tests there.
- **Full run.** `gate run --full`, `gate wsl --full` and `gate merge --full` ignore `affected` and `slow`. A full run
  happens once per merge batch, deploy or release, not per branch.
- **A script's list.** `gate affected WORKTREE [--step NAME] --args` prints `-p a -p b` (`--workspace` for all, nothing
  for none) for a manual run on another host; without `--args` it prints the reasons.

## A branch in progress, Dart tests, the Linux leg

The Linux leg keeps its build target between runs. Files that differ from the last commit built are unpacked with the
current time, so cargo sees them; all of them are when that commit is unknown.

Settings, all in the project's `agent-tools.toml`, that make `gate run` plan a branch the way a hand-written gate script
does; none is specific to a project.

- **Changes.** `[gate] changes = "branch"` takes the changed files as the merge base of REMOTE/MAIN and HEAD against the
  working tree plus the untracked files, so a branch not yet committed is gated as it stands (default `"tip"`:
  REMOTE/MAIN against HEAD). `--base REF` names another ref on `run`, `wsl` and `affected`.
- **Owners.** `[gate] owners = [{ path = "examples/providers/", package = "canoa-host" }]`: a changed file in no package
  that starts with `path` counts as a change of `package`, for tests that load files from outside any package.
- **Which steps.** `when` takes `!glob` to exclude and `re:REGEX` to search a path. `when_lines = ["regex"]` (with
  `when_lines_in = ["**/*.rs"]`) wants the step when a changed or removed line matches; either is enough. A `wsl_step`
  takes the same keys, so the Linux leg runs only for Linux changes: `when = ["re:(?i)unix|linux|pty"]`,
  `when_lines = ["cfg\\([^)]*(unix|target_os\\s*=\\s*\"linux\")"]`. `when_affected = ["pkg", ...]` (`"*"`: any) runs a
  plain command only when one of those packages is reached, with `affected = true` it also selects packages.
- **Slow tests.** `slow_file = "tools/slow.txt"` (absolute, `~`, or relative to the folder holding `.agents/`): one entry
  per line, `#` comments; a bare entry is a `--skip` filter on a `cargo test` step (always, also for a whole-workspace
  run); `flutter: x_test.dart` leaves a Dart test file out of a `select.dart` step and `flutter: some name` leaves the
  tests of that name out (`--name REGEX`). `--full` ignores the file.
- **Toolchains.** `by_rust_version = true` with `{toolchain}` in the run (`cargo +{toolchain} clippy --workspace ...`)
  runs one step per manifest `rust-version` (`NAME_1.89`), each on its own packages; `stable` for none.
- **Test files.** `select = { dart = "app", batch = 60 }` with `{tests}` in the run: the Dart tests under `app/` that
  import a changed file (directly or through one `lib` file), are changed, or name a changed asset or golden; all of them
  after a `pubspec`, `l10n.yaml` or `.arb` change; none means `SKIP`. `exclude = ["**/*_web_test.dart"]` leaves the files its globs match out of that selection and
  `only = [...]` keeps just those (globs match the path relative to the `dart` folder: two steps over one folder, one
  for the VM and one `only` for the browser tests). `select = { map = [{ match = "REGEX", test =
  "TEMPLATE" }] }` runs the step once per existing file a changed path maps to, with `{test}`, `{test_dir}` and
  `{test_stem}` in the run (a script's own test for the script).
- **Looking.** `gate run WORKTREE --plan` (and `gate wsl --plan`) takes no lock, runs nothing and prints each step's
  command (`PLAN name: ...`) or why it is skipped.
