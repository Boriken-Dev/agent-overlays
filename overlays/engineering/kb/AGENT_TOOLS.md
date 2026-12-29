# Agent tools: build slots, gates, merges, worktrees, Pages

Commands the engineering overlay adds for the work an agent does around a build: waiting for a free build slot, running
the checks a branch passes before it is merged, resolving merge conflicts without losing text, cleaning up worktrees
and configuring GitHub Pages. `repo-guard`, which gets commits out, is the release overlay's
(`$RELEASE_OVERLAY_ROOT/kb/RELEASE.md`) and reads the same configuration.

Every command is exposed via `[scripts]` and `skills/<name>/<script>.py`, runs under `$AGENTS_PYTHON` (or `python3`) and uses the standard library plus `duho`.

## Configuration

Two TOML files, each command reading only its tables. The overlay holds no default that names a project, a path, a
host or a person: a required key the files leave out is an error naming the file and the key, and a key the schema does
not know is refused with its path, so a misspelling is never silently ignored.

| File | Holds | Private to |
| --- | --- | --- |
| `<project>/.agents/agent-tools.toml` | `[repo_guard]` `[gate]` `[merge]` `[worktrees]` | the project |
| `~/.agents/agent-tools.local.toml` | `[identity]` `[build_slot]` `[gate]` `[wsl]` | this machine and person |

`$AGENT_TOOLS_LOCAL` names the machine file instead; otherwise it is `$AGENTS_HOME/agent-tools.local.toml`. Neither file
is ever committed. A table may appear in both files only with different keys (`[gate]` does: `lock` is the machine's,
the steps are the project's).

If a linked worktree has no project file, tools read it from the main checkout and report that path on stderr.

### Project file

```toml
[repo_guard]
main = "main"                 # default main
remote = "origin"             # default origin
checkout = "../checkout"      # a checkout of main to fast-forward after a push (path relative to the repository)
log = "deps_refreshes.md"     # one line appended per push of the deps branch
pre_push = [["cargo", "fmt", "--check"], "python tools/check.py"]   # extra commands; a string is split like a shell line
forbidden = ["^wip:"]         # extra regular expressions no commit message may match (one per line, case-insensitive)
ci_timeout = 3600             # seconds `repo-guard ci` waits for the run
ci_find_timeout = 120         # seconds it waits for the host to start the run
scan_allow = [                # blobs `repo-guard push`'s scan lets through (see below)
  { path = "cdn/vendor/*", kind = "wasm", ref = "deps", reason = "approved, offline web build" },
]

[gate]
restore = ["app/pubspec.lock"]            # checked out again after the steps
steps = [
  { name = "fmt",  run = "cargo fmt --all --check" },
  { name = "test", run = ["cargo", "test", "--workspace"], slot = true, env = { RUST_LOG = "warn" } },
  { name = "web",  run = "flutter build web", cwd = "app", when = ["app/**", "Cargo.lock"], slot = true },
]
wsl_steps = [
  { name = "clippy", run = "cargo clippy --workspace -- -D warnings" },
]

[merge]
rules = [
  { path = "CHANGELOG.md", how = "union" },
  { path = "Cargo.lock", how = "ours-then-run", run = "cargo metadata --format-version 1" },
]

[worktrees]
root = "**/wt/*"     # limit `worktrees` to worktrees whose path matches
```

A step is `name`, `run`, and optionally `when` (globs), `env`, `cwd` (relative to the worktree), `affected`, `full_when`, `slow` (see "Affected steps") and `slot` (default
false). `run` is a list (an argv) or a string split like a shell command line, so write paths with forward slashes and
use `sh -c '...'` for a pipeline; in `wsl_steps` a string is a bash line, run as is. `{worktree}` in `run` or `env` is
replaced by the worktree's path (in `wsl_steps`, by the unpacked clone's). Globs: `**` crosses directories, `*` and `?`
do not, a trailing `/` means everything below it.

### Machine file

```toml
[identity]            # repo-guard commit and push; required by them
name = "A Name"
email = "name@example.org"

[build_slot]          # all optional
limit = 8                                   # the ceiling: default 8, unless the limit file says otherwise
processes = ["cargo", "rustc", "flutter_tester", "dart build", "dart test", "dart compile"]   # the defaults
wsl = ["MyDistro"]                          # also count builds inside these WSL distributions (Windows)
dir = "$LOCALAPPDATA/build_slot"            # the state directory (default: that, else ~/build_slot)

[gate]
lock = "$LOCALAPPDATA/agent_gate.lock"      # the lock whole-workspace runs share ($VAR and ~ expand)

[wsl]                 # the Linux leg of `gate`
distro = "MyDistro"                         # required unless `exec` is set
home = "~"                                  # where the clone and the target live in the distribution
target_max_gb = 40                          # the target is cleared past this size
jobs = 4                                    # CARGO_BUILD_JOBS
exec = ["wsl.exe", "-d", "MyDistro", "-u", "builder", "--"]   # instead of the default wsl.exe -d DISTRO --: the argv that runs a command
```

## Commands

### `build-slot [--limit N] [--max-wait S] [--every S] [--settle S] -- CMD...`, `build-slot --status [--json]`

Runs a heavy build (a running cargo, rustc, Flutter test, Dart build or test) only while this machine has room for it.
With no command it only waits for room.

- Room is: available memory of at least a reserve for the build plus a floor left free (6 + 8 GB), on
  Windows as much commit left (6 + 4 GB where Windows sizes the page file), a CPU load below the core count
  (Windows: a half-second sample below 9 tenths of the cores), 20 GB free on the disk the build writes to
  (`$CARGO_TARGET_DIR`, else the current directory), and fewer heavy builds than the ceiling.
- A heavy build that has run for over ten minutes and whose process tree used practically no CPU (at most 2 % of one
  core) between two samples five seconds or more apart is idle and not counted: a test process its run left behind,
  say. A shorter wait for the network or a lock still counts. On Windows, on Linux and inside WSL; macOS counts all.
- Each number is a variable or a file in `<dir>`, the variable winning: `BUILD_SLOT_PER_BUILD_GB` / `per_build_gb`,
  `BUILD_SLOT_FLOOR_GB` / `floor_gb`, `BUILD_SLOT_COMMIT_FLOOR_GB` / `commit_floor_gb`, `BUILD_SLOT_DISK_FLOOR_GB` /
  `disk_floor_gb`, `BUILD_SLOT_MAX_LOAD` / `max_load`.
- The ceiling is `--limit`, else the one integer in `<dir>/limit` (read on every check, so editing it reaches callers
  already waiting), else `[build_slot] limit`, else 8.
- Callers are admitted first come, first served: each holds a ticket in `<dir>/queue` while it waits, and only the
  oldest live one is checked against the above, so its own lower `--limit` or fuller disk holds back those behind it.
- While it waits it says which measure is short and by how much (or how many callers are ahead), once, and again when
  that changes.
- Starts go through one gate (`<dir>/gate/pid`), held from the check until the new build shows in the process count or
  `--settle` seconds (default 20) pass, so two callers never take the same room. A gate whose holder exited is taken
  over. Nothing is ever stopped.
- The command's exit code is returned; only its output goes to stdout. Exit 1: no room within `--max-wait` (default
  7200), with what runs and what is short; 127: command not found, said at once, without queueing.
- The state files are those of earlier `build_slot.py` scripts, so old and new callers share one limit and one gate and
  may run at the same time.
- `--status` runs nothing, takes no slot and no lock and writes nothing. It prints the heavy builds running (system,
  program, pid, how long, the folder where it can be read, idle ones marked), the callers waiting, in order and since
  when, and what a new build is short of (the ceiling, memory, CPU, disk) beside each measure and its limit. It samples
  idle builds over one second. `--json` prints `{builds, ceiling, waiting, measures, short}`; times are UTC.

### `gate run WORKTREE [--step NAME]... [--out DIR] [--fail-fast] [--full] [--base REF] [--plan]`

Runs `[gate] steps`. Refuses a tree in the middle of a rebase, merge or cherry-pick or with unmerged paths. Takes the
gate lock (`[gate] lock`, a `mkdir` lock with a `holder` file inside; it waits, naming the holder, and takes over the
lock of a holder that is no longer running), runs each step through
`summarize-run` (and `build-slot` when `slot = true`), prints `PASS name`, `FAIL name` or `SKIP name`, checks the
`restore` files out again and releases the lock. A step with `when` runs only when a changed path against `REMOTE/MAIN`
matches one of its globs (every step runs when that ref does not exist). Each step's log and verdict are in `--out`
(default `gate_NAME` under the temporary directory), which `gate run` names on stderr when it starts and makes again,
parents included, before writing to it if a clean-up removed it. A run first removes the verdicts and logs an earlier one left
there for the steps it is about to run (`gate wsl`: `wsl.verdict` and the `wsl_*.log` of its steps), before it waits for
the lock, so a file that is there is this run's. Exit 1 when a step failed.

After the steps (not with `--step` or `--plan`) `gate run` runs `records audit` over the project for the last 7 days and
says `WARN audit: ...`, with the list in `OUT/audit.verdict`, when it finds something. It never fails the gate.

### `gate wsl WORKTREE [--out DIR] [--full] [--base REF] [--plan]`

Runs `[gate] wsl_steps` in a Linux distribution on a `git archive` of HEAD, under the same lock: the archive is unpacked
into `[wsl] home`/`gate_NAME`, each step runs there with `CARGO_TARGET_DIR` set beside it and `CARGO_BUILD_JOBS` from
`[wsl] jobs`, and `PASS wsl:name` or `FAIL wsl:name` is printed. The target is kept between runs and cleared once it
passes `[wsl] target_max_gb`; the clone is removed. The gate never runs `fstrim`: the distribution is shared, and a
trim ends any chance of recovering what another session deleted by mistake.

Work in the distribution takes the same memory and CPU as the Windows builds beside it. Hold a heavy run there that no
gate starts to a few cores (`taskset -c 0-4 CMD`), and look at `build-slot --status` first.

`git archive` stamps files with the commit time, which can be older than the last build, so cargo would not see the
change. The commit built and, for each file and folder, when its content last changed are kept beside the target
(`gate_NAME-target.built-tree`), and each unpacked file gets that time: what differs from the last commit built gets the
current time, and so does everything when that record is missing. A change stays newer than a step's last build even
when that step was left out of the run that brought it.

### `gate merge BRANCH [-C DIR] [--no-push] [--out DIR] [--full]`

In a repository on its main branch: refuses a branch that is not a fast-forward of main or whose commits carry agent
attribution, fast-forwards main, runs `run` and `wsl` under one lock and, only if all passed, pushes through
`repo-guard push`. After a failed check main stays advanced locally and the output names the `git reset --hard` that
undoes it.

### Affected steps

`affected = true` on a step of `steps` or `wsl_steps` that runs one cargo command (`cargo test --workspace ...`,
`cargo clippy --workspace ...`) makes `gate run` and `gate wsl` run it on the packages the branch reaches. The
changed paths are those against `REMOTE/MAIN` (every step runs whole when that ref does not exist); the workspace comes
from `cargo metadata --format-version 1 --no-deps`. A package is reached when a changed file is under its directory
or when it depends on a reached package (normal, dev or build dependency, transitively). The step then runs with
`-p NAME` for each in place of `--workspace`; its other arguments stay, and `--exclude NAME` removes a package from
the set. The step must not name `-p` itself.

| Key | Meaning |
| --- | --- |
| `affected` | `true` to select packages |
| `full_when` | globs (like `when`) that mean the whole workspace; `Cargo.toml`, `Cargo.lock`, `rust-toolchain[.toml]` and `.cargo/**` of the workspace always do |
| `slow` | `[{ package = "x", skip = "live_" }]`, `skip` a string or a list: libtest name filters passed as `--skip` after `--` (a `cargo test` step) unless package `x` itself has a changed file; a whole-workspace run keeps them |

With no package reached the step is `SKIP`. The package list and the file or dependency behind each package are printed
and written to `OUT/NAME.affected`. `--full` on `gate run`, `gate wsl` and `gate merge` ignores `affected` and `slow`.

### Planning a branch

Keys that let a step follow the change set (see the gate skill for the rules in prose):

| Where | Key | Meaning |
| --- | --- | --- |
| `[gate]` | `changes` | `tip` (default) or `branch`: the merge base against the working tree and untracked files |
| `[gate]` | `owners` | `[{ path, package }]`: files outside every package that a package's tests load |
| step | `when`, `when_lines`, `when_lines_in` | globs (`!` excludes, `re:` is a regex) and regexes over changed lines; also on `wsl_steps` |
| step | `when_affected` | package names (`*` any) one of which must be reached for a plain step to run |
| step | `slow_file` | a list of tests left out (`--skip`, `flutter:` entries); ignored by `--full` |
| step | `by_rust_version` | one step per `rust-version`, `{toolchain}` in the run |
| step | `select` | `{ dart = DIR, batch = N, exclude = [GLOB], only = [GLOB] }` (`{tests}`) or `{ map = [{ match, test }] }` (`{test}`, `{test_dir}`, `{test_stem}`) |

`gate run --plan` and `gate wsl --plan` print `PLAN name: command` for each step that would run and a `SKIP` line, with
the reason, for each that would not, taking no lock; `--base REF` names the ref the changes are taken against.

### `gate affected WORKTREE [--step NAME] [--args] [--base REF]`

Prints the same selection and reasons without running a step; `--step` applies that step's `full_when` and `slow`.
`--args` prints only the cargo arguments, for a run on another host: `-p a -p b` (then `-- --skip X` for the
filters), `--workspace` when the whole workspace is reached, nothing when no package is.

### `gate lock LABEL -- CMD...`

Runs a command while holding the gate lock, waiting for it like the other gates.

### `merge ...`

| Command | Does |
| --- | --- |
| `union FILE...` | Resolves every conflict by keeping HEAD's side, then the incoming lines it lacks; stray Windows-1252 bytes are read as such and the file written as UTF-8; a line without a letter or digit (a brace, a blank) is structure and never dropped |
| `show FILE` | Prints, for each conflict, the word-level differences between its sides |
| `pub-lock OURS THEIRS OUT` | Merges two `pubspec.lock` files package by package |
| `dupes FILE...` | Lists lines that start like a nearby line (what a union leaves when both sides of a changed paragraph were kept); exit 1 if any |
| `fix-utf8 FILE...` | Turns bytes that are not UTF-8 into the Windows-1252 characters they were; a file that would hold a C1 control is refused |
| `rows FILE` | Merges Markdown table rows keyed by the first cell |
| `both-blocks FILE` | Both sides appended a brace block before the same closing lines: keeps both, closing the first; any other conflict is refused and left as it is |
| `continue [-C DIR] [--rounds 40]` | Continues a rebase or cherry-pick, resolving each conflicted path by the first `[merge] rules` entry whose `path` glob matches |

A rule's `how` is `union`, `rows`, `both-blocks`, `pub-lock`, or `ours-then-run` (take HEAD's copy, then run `run` to
regenerate it: a lock file). `continue` stops, naming the path and staging nothing, on a path no rule matches or when a
resolved file would still hold a marker. Exit 0 finished, 1 a path needs a person, 2 the round limit. Every resolver
refuses to leave a conflict marker.

### `worktrees [-C DIR] [--root GLOB] [--remove]`

Lists each linked worktree as `merged` (all its patches are in `REMOTE/MAIN`, by `git cherry`) or `open`, with the size
of its `target/`. `--remove` removes the merged ones with `git worktree remove` and skips one with uncommitted changes.

### `configure-pages OWNER/REPO [--tag-pattern v*] [--branch B] [--dry-run]`

Applies the three repository settings a Pages workflow cannot set for itself (default workflow permissions when a Pages
job relies on them, Pages building from Actions, and the `github-pages` environment allowing the release tag pattern and
the default branch). Needs `gh`, authenticated, with admin rights. Failures are listed at the end, exit 1.

### `repo-guard` (release overlay)

`repo-guard commit|push|deps|ci|watch`: commit and push under the configured identity with the commit-message rule,
refresh a deps branch, run CI once, follow a commit's runs. See `$RELEASE_OVERLAY_ROOT/kb/RELEASE.md`.

## The commit-message rule

One rule, used by `repo-guard` and `gate merge` (`lib/python/agent_tools.py`): a commit message may not carry a
`Co-Authored-By:` line naming a model or an assistant, any `*-Session:` trailer, a session URL, or a "Generated with"
footer (with or without the robot emoji). A co-author line naming a person is ordinary and passes. `[repo_guard]
forbidden` adds patterns.

### `scan_allow`

`repo-guard push` refuses every blob `tools/build.py scan --all-refs` flags. A `[repo_guard] scan_allow` entry lets a
named blob through when a repository is allowed to carry it: `path` is a glob over the blob's path (`*` crosses `/`),
`kind` (optional) the kind the scan names (`wasm`, `pdf`, ...), `ref` (optional) a ref the blob must be reachable from at that
path (`REF`, else `REMOTE/REF`), `reason` the text printed. A blob passes only when every path it has had in any ref is
allowed. Each allowed hit prints `allowed: PATH (reason)`; anything
else is still listed as `refused KIND: ...` and the push stops. A scan that cuts a list short (`... N more`) cannot be
matched row by row, so none of its hits is allowed. `build.cfg`'s `[deps] allow` is separate: it makes the scan itself
skip a kind at a path and prints nothing.

## `leak-check`: the private store

A `[agents_paths]` table in the repository's private `leak-check.toml` makes `leak-check` strict about the
private agent directory: a path into it (its plans, findings, decisions, kb, tools, references, scratch and the like)
is a `private store path` hit in every file and nothing waives it; a plain mention of the directory is still a hit,
except in files matching `allow` globs, for a tool that keeps its own files in a directory of that name.

```toml
[agents_paths]
allow = ["docs/hooks.md", "crates/providers/**"]
```
