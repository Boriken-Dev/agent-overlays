# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- engineering: the command hook stops `find /` in Git Bash on Windows, which also walks the registry and fills the machine's memory, and says what to run instead; `FIND_ROOT=1 find / ...` runs it all the same.
- release: `build.py deps subset PKG... --out DIR` writes what builds some members of a Cargo workspace with no network, with only the crates they need from the deps branch, and prints the cargo line to run there (`--features`, `--no-default-features`, `--target`, and `--dev` for a folder where their tests run).
- release: `[deps.pub] lock` in `build.cfg` also takes a list of `pubspec.lock` files, and `--pubspec-lock` may be repeated: the deps branch carries the packages of all of them, and one offline pub cache serves every app.

### Changed

- engineering: every tool run with the agents venv's Python writes UTF-8, so a character outside the Windows code page in a scanned file or a record no longer ends it with `UnicodeEncodeError`.
- engineering: the guard hook lets `wsl --shutdown` and `wsl --terminate` run with `WSL_STOP=1` in front, and says so when it refuses.
- release: `build.py flutter precache-check --platform web` also fails when a Flutter that names its web SDK (`bin/internal/flutter_web_sdk.version`) has another one, or no stamp, in `bin/cache/flutter_web_sdk.stamp`.
- engineering: **Breaking:** closing a plan (`plans status NAME done`) or a record (`records mv` to done, processed and the like) needs evidence: `--commit SHA` on origin's default branch, `--owner "<quote>" --date`, or `--moved-to`. Open progress boxes and `--force` need `--owner`; a record that names a platform, device, live service or CI needs `--verified`; `records add` and `set` no longer set a closing status.

### Removed

- engineering: **Breaking:** `plans migrate` and `decisions migrate`, and the reading of plans and decisions at the root of their folder, of `INDEX.md` and of a `Status:` line: a plan or decision lies in the folder of its status.
- engineering: `build-slot` no longer promises to share its gate with the script it replaced.

### Fixed

- private-sync: two syncs of one store at the same moment no longer fail with "Cannot rebase onto multiple branches".
- private-sync: a pull that fails for another reason than a conflict (a lock another process holds) says what git said.
- engineering: `build-slot` judges Windows' commit left apart from free memory, with a floor of its own (`commit_floor_gb`: 4 GB where Windows sizes the page file, else the memory floor), and `--status` shows both.
- engineering: `build-slot` ends at once on a command that is not found, without queueing.
- engineering: `build-slot` does not count a process over ten minutes old that uses no CPU (Windows, Linux and WSL).
- engineering: `gate` makes its log folder again when it has been removed, and says which folder it uses.
- engineering: `gate` says when it reads the main checkout's `.agents/agent-tools.toml`, and record providers read it from there too.
- engineering: `gate wsl` makes cargo rebuild what changed since the last build in the kept target.
- engineering: `leak-check` reads plan names from status folders, and from the main checkout in a linked worktree.
- engineering: `leak-check` knows the repository's name in a linked worktree, whatever the worktree's folder is called.
- engineering: `leak-check` no longer matches a longer phase number against a shorter allowed one.
- private-sync: `private-sync sync` pulls and pushes the branch checked out in the folder it is given, and undoes a pull that conflicts: nothing is committed and it exits 1.
- private-sync: the `session-start` hook undoes a pull that conflicts, links from the local copy and still exits 0.
- private-sync: `private-sync link` links a linked git worktree's `.agents` to the main checkout's, and makes no store branch for it unless a name is given.
- private-sync: `private-sync link` and `sync` list the files the ignore rules leave out and the kept types an existing ignore file lacks.
- release: `flutter-sdk image` reads the engine an image holds from `bin/cache/engine.stamp`, so it no longer refuses a good image of a Flutter branch with a web engine of its own.
- release: `build.py deps check --ref` and the check that ends `deps refresh` read the commit with two git processes instead of one or two for each file.
- release: `build.py deps` adds a missing deps checkout on a local deps branch, reuses a worktree that has it, finds `REPO-deps` beside the main checkout from a linked worktree, and fast-forwards a checkout on that branch.
- release: `repo-guard commit` commits as the configured identity when `GIT_AUTHOR_*` or `GIT_COMMITTER_*` is set too.
- release: `repo-guard push --branch` does not leak-check the deps branch, which holds other people's packages.
- release: `repo-guard push` refused after something went out says what was pushed and what was not.
- release: `repo-guard push` refreshes deps only when `build.py deps check` fails.
- release: `flutter_web_sdk.py build` takes the web sources with LF line ends on every platform.
- python: the reference `test.yml` pins its floors with `tools/floor_constraints.py`.
- `tools/make_icons.py --check` compares size and pixels instead of PNG bytes.
- engineering: `leak-check` takes a package that a manifest or lock file names, and a field defined in code, as the tree's own names too, and `public_names` in `.agents/leak-check.toml` adds a name only the repository can know is public; the plan's file name still is a hit.
- engineering: `leak-check` takes a folder's name in either spelling (`my-parser/` for `my_parser`) and a definition with the repository's name in front as the repository's own, so a plan of that name is no hit; the plan's file name still is.
- engineering: `plans` skips a `_` extra of a plan in the old `<name>.md` plus `<name>/` layout too, so `validate` does not fail it as a sub-plan.
- engineering: `plans migrate`, `set`, `edit` and the status verbs no longer drop or cut a `Status:` or `Executor:` line that says more than a value or runs over several lines, no longer join blank lines elsewhere in the body, and refuse to rewrite a frontmatter value that runs over several lines.
- engineering: `plans --dir` finds the plans of a project or `.agents` folder it is given, not only of the plans folder itself.
- engineering: a sub-plan closed or parked on its own shows as done or on-hold, instead of its parent's status.
- engineering: `plans` no longer takes a queue or a note at the plans root for a plan; `plans migrate` leaves it where it is and lists it.
- engineering: `build-slot` (and a gate step with `slot = true`) admits a heavy build by what the machine has, not by a count alone: memory for the build above a floor, CPU load below the core count and free disk where it writes, each settable by a variable or a file beside the limit file; the limit is now only a ceiling.
- engineering: the gate lock of a process that is no longer running (a killed `gate`) is taken over, saying so, instead of being waited on forever; a process that may not be opened counts as running.
- engineering: `gate wsl` no longer runs `fstrim` as root in the distribution after clearing a target.
- engineering: `gate` removes the verdicts and logs an earlier run left for the steps it is about to run, so an old PASS is never read as the new one.

### Added

- engineering: `build-slot --status` (`--json`) shows the running builds, who waits and what a new build is short of.
- engineering: `leak-check` takes `[[allow]]` entries in the private `leak-check.toml`, each for one text of one class in the files of one glob, with a reason.
- private-sync: new stores keep `*.rs *.dart *.ts *.js *.c *.h *.go *.lock *.patch` and leave out `target/` and `node_modules/`.
- rust: the reference `release.yaml` gates a release on an mdBook guide's build and dispatches `docs.yaml` at the tag.
- rust: the standards name `coqui_syshttp::stream::Dialer` and `coqui_sslcontext` for TLS that is not HTTP, and `<app>/<app>.cfg` for an application's file; `RUST.md` says how to link with lld on ARM64 Linux.
- engineering: before a first release, formats and protocols stay at version 1 (`REPO.md`); a brief says which processes an agent may stop (`PARALLEL.md`).
- engineering: `records audit`, a read-only report of closed records without real evidence, uncommitted work and decisions without the owner's word; `gate run` ends with it as a warning.
- engineering: the rules "Doing what was asked" and "Closing records", with a pointer in the always-on rules; the always-on rules also name `encoding="utf-8"` for scripts that write files, what a script may delete, and the exact ignore names in place of `CLAUDE*`.
- engineering: a `pre-tool` hook (`hooks/guard.py`) refuses, naming the safe form: Python reading its script from standard input, kills by process name or pid file, stopping or compacting WSL, pattern deletes at the top of a shared scratch folder, a `cd` inside a compound command, `rm` on a path built from a variable, `-c` code in double quotes holding a backtick or `$(`, a `Start-Process` that leaves a console window, shell wait loops, `ssh` without `BatchMode=yes`, and an `Agent` call with no `model`. It returns at once, before loading its parser, for a call that is neither a shell's nor an agent's.
- engineering: `lib/python/sitecustomize.py` makes the Python of the shared agents venv refuse `python -`, under `-I` too.
- rust: an address in text (a connection string, a file's or folder's URI) is read by `guamo`, in the dependency standard.
- python: shared test and CI files under `repo/` (`tests/hermetic.py`, the mutation runner, `tools/floor_constraints.py`) and the `pyshared` skill, which adopts them in a repository and checks that its copies are equal.
- engineering: `workspace-review`, a review of several related repositories together: `repo-review` for each, then who owns what, what is written twice, where pins and standards drift and what is missing.
- release: `flutter-web-sdk` rebuilds platform dills and DDC SDKs for Dart-only web-engine patches with the base engine's Dart SDK, and publishes a derived engine release with a provenance manifest and the unchanged base artifacts.

- release: `oci pull` reads Windows container images (the files under `Files/` of each layer, `Hives/` ignored, the index entry chosen by `os`, `architecture` and `os.version`) and skips foreign or non-distributable layers with a note instead of fetching them; `[flutter] engine_image` and `engine_image_path` may be tables by platform (`windows-x64`, `linux-x64`, `linux-arm64`), so `sdk install` takes the engine cache of each platform from its own image.
- release: `build.py oci pull REF --out DIR [--platform OS/ARCH] [--path PATH ...]` writes the chosen files of a container image from any registry that speaks the distribution protocol, in standard-library Python with no docker, podman or skopeo and no repository configuration: Bearer and Basic challenges, image indexes by platform, every blob checked against its digest, gzip and plain layers with whiteouts, nothing written outside the folder, logins from the environment or docker's and podman's auth files. `sdk install` takes the Flutter engine cache from an image with `[flutter] engine_image` and `engine_image_path`; `engine_release` is demoted to an explicit fallback that an image overrides.

- release: `build.py` mirrors the pinned Flutter engine's release on the deps branch (`[deps.engine]`, `folder` and `include`): `deps sync` writes `engine/REVISION/` with the release's `MANIFEST.txt` and assets, each verified by its hash, `deps check` holds the branch to it, and `sdk install --deps` precaches from it with no network request.
- release: `build.py` keeps the files below a directory a Rust source names the front of (`include_str!(concat!("../doc/", $name, ".md"))`), with their `.cargo-checksum.json` entries, so a proc macro that includes its documentation builds from the vendored crate; `deps check` names a mirror that left them out and `deps sync` rewrites it.

- engineering: `leak-check` reads `allow_model_coauthor = true` in a repository's private `.agents/leak-check.toml` as an explicit opt-in that lets a `Co-Authored-By:` trailer through; session trailers, session links and "Generated with" footers stay hits, and with the key absent every attribution is a hit as before.
- engineering: `gate` plans a branch the way a hand-written scoped gate does, each part a project setting: `[gate] changes =
  "branch"` (merge base against the working tree and untracked files), `owners` (files outside any package that a package's
  tests load), `when` with `!glob` and `re:` entries and `when_lines` over changed lines (also on `wsl_steps`, so the Linux
  leg runs only for Linux changes), `when_affected`, `slow_file`, `by_rust_version` (one step per `rust-version`),
  `select` (the Dart tests that import a changed file, and a changed script's own test file), `--base REF`, `--plan` (print
  each step's command or skip reason, run nothing, take no lock) and `--no-lock`.
- engineering: a repository that implements the public `.agents` convention commits a `.leak-check-allow` naming, per file
  glob and exact phrase (`.agents/skills`, `.agents/AGENTS.md`, the bare folder, ...), which occurrences of `.agents` are not
  leaks, each entry with a required reason. A path into the private store is never allowed, the report counts what each entry
  allowed, and a phrase that matched nothing is reported stale.
- engineering: `leak-check --gate` fails a scan in which a class of pattern did not run (INCOMPLETE) instead of passing it, and
  `--install-hook pre-push|pre-commit` writes a git hook that runs the gate (skipped by `--no-verify` or
  `AGENTS_LEAK_CHECK_GATE=off`, which it logs; a hook it did not write is never replaced).
- private-sync: `link --prefer-project` backs the project's `.agents` up and puts its files into a store that is the
  partial side; a refusal says whether one side is a strict subset of the other.
- engineering: `AGENTS_SCOPE_PIN=1` keeps `AGENTS_PROJECT_ROOT` when a command runs from another project's directory.

- private-sync: the turn-end hook returns at once. It records the request and starts the sync as a detached runner with a
  single-flight lock, so turns that end during a sync join its next pass instead of racing it and the hook no longer
  reports `hook-failed private-sync turn-end timeout`. The runner syncs every linked store with uncommitted or unpushed work,
  not only the project's, runs git without auto-maintenance and with a per-call timeout, retries a rejected push, leaves a
  failure the next hook reports, and logs each git step's seconds. `background`, `interval`, `git_timeout`, `stale`,
  `sweep_interval` and `maintenance_interval` are settings; maintenance (`worktree prune`, `gc --auto`) is its own step.

- engineering: the plans skill documents migrating a legacy plans, findings and decisions store and the gaps the migrate commands leave.

- engineering: the command `blob-scan <repo>` finds the blobs a malware or archive scanner may refuse (archives, encrypted data,
  executables, key files, git packs, opaque binaries) in every ref of any repository, with nothing but git. `skills/blob-scan/SKILL.md`
  says how it differs from the shared `build.py scan`.
- engineering: the command `leak-check-history ROOT` scans the whole history (blobs, messages, paths, identities) of every
  repository under ROOT with `leak-check`'s pattern file, and labels a hit in someone else's commit `UPSTREAM`. The owner's
  identities are the pattern file's optional `ours` list, else `git config`.
- release: `flutter/` and `kb/FLUTTER.md`: the tools that mirror Flutter's repository and engine artifacts, install an SDK from the
  mirrors and build its container images (`flutter-mirror`, `flutter-artifacts`, `flutter-sdk`).
- engineering: the command `context-check` warns about agent context files outside the standard places (`AGENTS.md` and
  `AGENTS.*.md` in a directory and in its `.agents`; `AGENTS_DIR` and `AGENTS_CONTEXT` change the names): another tool's file
  such as `CLAUDE.md`, `GEMINI.md` or `.cursorrules` (with where its text goes), a misnamed `agents.md`, and a `.agents` folder or
  `AGENTS.local.md` that a commit would hold. `--allow` leaves out a path the project keeps on purpose. `flows/REPO.md` states the
  standard.
- engineering: `records` can keep a folder's records in GitHub issues or pull requests instead of Markdown files
  (`.agents/records.toml`, `provider = "github"`): the issue number is the record's name, a `status:<status>` label its status,
  and the other frontmatter fields a block at the top of the issue's text. It runs through the person's own `gh` login.
  GitLab issues and merge requests (`provider = "gitlab"`, through `glab api`) and Jira issues (`provider = "jira"`, REST, the
  token from the environment variable `token_env` names) work the same way.
- engineering: `lib/python/agent_tools.py`, the reader of the two agent-tools files (`<project>/.agents/agent-tools.toml`, the
  machine's `agent-tools.local.toml`; unknown keys refused with file and key) and the one commit-message rule: no
  `Co-Authored-By:` naming a model or an assistant, no `*-Session:` trailer, no session URL, no "Generated with" footer.
- engineering: the commands `build-slot` (heavy builds only while a slot is free, sharing its limit file and gate directory with
  the earlier scripts), `gate` (`run`, `wsl`, `merge`, `lock`: a project's steps under the shared gate lock, the Linux leg, the
  fast-forward merge that pushes through `repo-guard`), `merge` (conflict resolvers that keep both sides, and a rebase or
  cherry-pick loop that applies them by rule), `worktrees` (merged worktrees and their `target/` sizes, `--remove`) and
  `configure-pages` (the repository settings a Pages workflow cannot set for itself). `kb/AGENT_TOOLS.md` has the schema and
  each command.
- engineering: `leak-check` reads `[agents_paths]` in its private `leak-check.toml`: a path into the private agent directory is
  then a hit nothing waives, and a plain mention is allowed only in files the `allow` globs name.
- release: the command `repo-guard` (`commit`, `push`, `deps`, `ci`): commits and pushes under the configured identity with the
  commit-message rule, runs `dotagents leak-check` and the repository's `build.py scan`, refreshes and pushes a deps branch, and
  runs CI once on a throwaway tag. The overlay now requires `engineering`.
- The `Test` workflow also runs the engineering overlay's tests.

- The eight overlays `engineering`, `net`, `node`, `private-sync`, `python`, `recovery`, `release` and `rust`, as they stood on the
  `repo` branch of `jose-pr/dotagents`, which keeps their earlier history.
- `catalog.toml`, listing each overlay with its summary, icon, homepage and tags, for stores that read catalogs.
- An `[about]` table in each overlay's `overlay.cfg` (summary, icon, homepage, repository, license, tags) and an `icon.png`
  drawn by `tools/make_icons.py`. Nothing in them changes what an overlay does.
- `tools/validate.py` and the manual `Validate` workflow.

- release: `repo/tools/build.py`, a standard-library build tool a repository copies into its `tools/` and configures with
  `tools/build.cfg`; `self check` and `self update` keep the copy equal to the overlay's, and `help config` prints every
  configuration key with its default. `kb/BUILD.md` says how to adopt and update it.
- release: `build.py deps` (`sync`, `check [--quick] [--ref REF]`, `use`, `refresh`, `path`, `init`) keeps a `deps` branch of
  vendored crates equal to `Cargo.lock`, and `build.py scan` refuses archives, executables, keys, wasm and opaque binaries in
  a tree, a commit or all of history, with `[deps] allow` for the exceptions.
- release: the Flutter section of `build.py`: pub packages (`[deps.pub]`) and CDN files (`[deps.cdn]`) on the deps branch with a
  coverage check of `pubspec.lock`, `offline plan --json`, `flutter junctions` and `flutter precache-check`.
- release: `build.py sdk check` (lint an SDK lock, cover the deps pin, compare `[[sdk.agree]]` facts, `--online` publisher
  hashes) and `build.py sdk install` (rustup, toolchains, archives, git items, virtual environments, `env.sh` and `env.ps1`,
  every download verified; `--check` and `--print-system`).
- release: `build.py release` (`matrix`, `build --target [--offline]`, `universal`, `image --arch`, `verify`): per-target
  binary archives with `SHA256SUMS`, a universal macOS binary, OCI image archives, and a static-link check, all from
  `[release]` in `tools/build.cfg`.
- release: `repo/tools/public_api.py` (check or update public API snapshots, one file or one per package) and
  `repo/tools/apk.py` (forbidden strings with a planted control, permissions, ABIs, required libraries of a built APK),
  configured by `[public_api]` and `[apk]` in `tools/build.cfg`.
- A `Test` workflow running the release overlay's tests on Linux, Windows and macOS at Python 3.11 and 3.14.

### Changed

- private-sync: a store's default ignore rules, and a new project branch's, deny everything except the file types they name
  (`AGENTS_STORE_IGNORE=allow-all` writes the earlier rules and is logged). A store that already has the earlier block keeps
  it and each sync prints one line saying so.
- engineering: a command run from inside another project's directory uses that project, not `AGENTS_PROJECT_ROOT`.

- rust: `unsafe` is allowed when proved necessary (no safe API does it, or a measured performance need), with the reason kept in
  the list of allowed files; a limitation kept only to avoid `unsafe` is a defect.

### Fixed

- engineering, release: `blob-scan`, `build.py scan --all-refs`, `repo-guard`'s `scan_allow` and `leak-check-history` judge a blob under every path it has had. Git lists a blob once, under one of its paths, so one allowed at a path (or named harmlessly there) passed although it also lay at another. A repository takes the `scan` part with its next copy of `tools/build.py`.
- python: the reference test workflow runs its Python 3.9 jobs on `ubuntu-24.04`; setup-python has no 3.9 for Ubuntu 26.04.
- engineering: `plans next` on a plan whose only open phase is blocked says so, instead of calling every phase checked.
- private-sync: adopting a `.agents` into a store copies into a sibling directory and renames it into place, and skips a
  symlink that points nowhere with a warning, so a failure no longer leaves a partial store.
- release: `build.py scan` no longer flags text in a single-byte encoding (ISO-8859-1, Windows-1252, or UTF-8 holding a stray
  such byte) as an unrecognised binary. Text with no NUL, no control character but tab, LF, FF and CR, and at most 10% of its
  bytes from 0x80 up passes and is reported as `NOTE text, not UTF-8`; a private key in it is still refused, and binaries,
  random bytes and UTF-16 are still flagged.
