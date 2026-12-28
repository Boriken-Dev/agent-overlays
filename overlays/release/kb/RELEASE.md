# Release flow (host-agnostic)

`tools/release.py` automates a release: an agent-driven **commit-plan loop**,
then tag + **CI monitoring** that works the same on GitHub and GitLab. The
VCS-host surface (remote parse, CI monitor, push) lives in `tools/hosts.py`
behind a `ReleaseHost` base with `GitHubHost` / `GitLabHost` impls; everything
else in `release.py` is host-agnostic.

## Commit-plan loop (host-agnostic)

The script never invents commits. You (the agent) decide commit boundaries:

1. **Emit context** — `release.py --emit-plan-context` prints, as YAML (or JSON
   if PyYAML is absent): `status --porcelain`, `diff --name-status`, `--stat`,
   per-file patch excerpts, and the highest-priority `RELEASE.md` found
   (`RELEASE.md` > `.agents/RELEASE.md` > overlay `kb/RELEASE.md`).
2. **Write a plan** — produce a YAML/JSON commit plan:
   ```yaml
   version: 1
   commits:
     - message: "feat: ..."
       add: [{ path: "src/x.py" }]        # whole-file stage
     - message: "docs: ..."
       patches: [{ path: "README.md", apply: "<unified diff>" }]  # partial stage
   ```
   Split logical commits (feature+tests / docs / CI) — never one omnibus.
   **No agent attribution** in messages (no `Co-Authored-By:` naming a model, no
   session trailer/URL). `type: desc` format.
3. **Apply** — `release.py --commit-plan plan.yml` (add `-y` to skip the
   confirm). Requires a clean index; applies each commit via `git reset` +
   `git add`/`git apply --cached` + `git commit -m`.

## Tag + push (v* consent hard-stop)

Before tagging, run `records audit --since <the last release's date> .` (the engineering overlay's `records` skill) and
settle what it reports.

`release.py <major|minor|patch|x.y.z>` bumps from the latest `v*` tag, runs
`validate_repository` (README/CHANGELOG/kb checks; `--force` overrides), and
creates an annotated `v<version>` tag.

**A v* tag is NOT auto-pushed.** Pushing it is irreversible, so the tool
hard-stops (exit 3) and hands back for explicit per-release consent:

```
git push && git push origin v<version>   # do it yourself, or
release.py <version> --push               # push in this run (explicit consent)
```

`ci-*` tags would be safe to auto-push, but this tool only mints `v*` tags.

## CI monitoring (uniform across hosts)

After a push, unless `--skip-ci` (alias `--skip-pipeline`), the tool monitors CI
for the tag and prints a one-line verdict. The host is auto-detected from
`origin`:

- **GitHub** (`github.com`, GHE, any `*github*` host): via the `gh` CLI —
  `gh run list --branch <ref> --json ...`, then `gh run watch` to completion.
  `gh` handles auth. If `gh` is absent → clean `status: unknown`,
  "gh CLI not found", no crash.
- **GitLab** (`gitlab.com`, self-hosted `*gitlab*`): shells to an external
  `gitlabq` tool (resolved via `$GITLABQ` or `PATH`) running `pipeline-monitor`.
  If `gitlabq` is not installed → clean `status: unknown`, "GitLab CI monitoring
  unavailable", no crash. `gitlabq` is an optional external tool, not vendored.
- **Unknown host** → `status: unknown`, never crashes.

To follow the runs of a push by hand, use `repo-guard watch`, not `gh run watch` piped through `tail`: a commit can
have several runs, and the last lines can show one that passed while another failed.

All hosts return the same shape:
`{status: success|failed|unknown|error, message: "...", ...extras}`.

## repo-guard

`repo-guard` gets commits out of a repository under one identity, with one rule for commit messages. It reads the engineering
overlay's configuration (`$ENGINEERING_OVERLAY_ROOT/kb/AGENT_TOOLS.md`): `[identity]` in the machine file, `[repo_guard]` in the
project's.

```text
repo-guard commit [-C DIR] -m MSG [-a] [PATH...]
repo-guard push   [-C DIR] [--no-deps | --branch NAME]
repo-guard deps   [-C DIR]
repo-guard ci     [-C DIR] [--ref REF] [--timeout S] [--find-timeout S] [--every S] TOPIC
repo-guard watch  [-C DIR] [--timeout S] [--find-timeout S] [--every S] [REF]
```

- `commit` refuses a message carrying agent attribution (a `Co-Authored-By:` naming a model or an assistant, a `*-Session:`
  trailer, a session URL, a "Generated with" footer; a person's co-author line is fine) and commits as the identity.
- `push` checks every commit above `REMOTE/MAIN` (author and committer are the identity, no forbidden trailer), that HEAD
  fast-forwards `REMOTE/MAIN`, the engineering overlay's `leak-check` script, the repository's `tools/build.py scan --all-refs` and each `pre_push`
  command; a blob the scan flags is refused unless `[repo_guard] scan_allow` names it (reported as `allowed: PATH (reason)`;
  `$ENGINEERING_OVERLAY_ROOT/kb/AGENT_TOOLS.md`); then pushes `HEAD:MAIN` and fast-forwards `[repo_guard] checkout` when set. When `tools/build.cfg` has a `[deps]`
  table and a file it names changed, `deps check` checks the pinned commit or, without a pin, the published deps branch.
  Only a failed check triggers refresh. The files are each `[[deps.vendor]]` `lock` (`[deps] cargo_lock` when
  no vendor is listed), the `[sdk] lock` (default `tools/sdk.lock`) when a vendor is an `item`, `[deps.pub] lock`, each
  `[[deps.tree]]` `pin` and `[deps.cdn] index`. With nothing to push it still runs the checks. A `push` refused after
  something went out exits 1 and ends with `pushed: BRANCH SHA, ...; not pushed: ...`.
- `push --branch NAME` pushes HEAD to `NAME` instead, with the same checks and fast-forward rule against `REMOTE/NAME` (a
  new branch has every commit not yet on the remote checked): a deps branch of a repository without `tools/build.py`. The deps
  branch (`[deps] branch` in `tools/build.cfg`, else `deps`) is not read by `leak-check`, as with `deps`: it holds other
  people's packages.
- `deps` runs `tools/build.py deps refresh`, scans the deps checkout, pushes the deps branch and then main, and appends a line to
  `[repo_guard] log`.
- `ci` tags `REF` (default main) as `ci-TOPIC-<UTC yyyymmddHHMMSS>`, pushes it, waits for the run through the release host,
  prints each job's conclusion and the failed steps' last lines, and deletes the tag locally and on the remote even when the run
  fails. Exit 0 only when the run succeeded.
- `watch` follows every workflow run of `REF`'s commit (default HEAD; GitHub only) until all finish, prints each run's jobs,
  and names each job that did not succeed in its last line. Exit 0 only when none failed.

Exit codes: 0 ok, 1 refused or failed, 2 configuration or usage.

## Notes

- Perf/CI claims in release notes come from CI, not local runs. The monitor
  output is factual signal — quote it, don't editorialize.
- Python 3.9 floor; stdlib + `subprocess` only (plus optional PyYAML for plan
  I/O). `gh`/`gitlabq` are invoked as subprocesses.
