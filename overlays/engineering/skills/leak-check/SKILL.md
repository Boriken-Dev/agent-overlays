---
name: leak-check
description: Scan a repository working tree and commit messages for private `.agents/` paths, plan names, decision IDs, personal/infra markers, and AI attribution trailers before commit or release.
---

# leak-check

Use `leak-check` (`skills/leak-check/leak_check.py`) before any commit, handoff, push, or release tag to verify no private notes or attribution trailers leak.

## Running

```bash
$AGENTS_PYTHON -I $ENGINEERING_OVERLAY_ROOT/skills/leak-check/leak_check.py --help
```

When the overlay's `[scripts]` launcher is on `PATH`, invoke `leak-check` directly.

## Plan names

Read from the nearest `.agents/plans/` (a linked worktree: from the main checkout), `<status>/<name>.md` and
`<status>/<name>/README.md` alike.

## Public `.agents` convention

A repository that implements the public agent-folder convention (reads `.agents/skills`, `.agents/AGENTS.md`, ...) commits
`.leak-check-allow`: `[[allow]]` tables of `files` globs, exact `phrases` (`.agents/skills`, `.agents`, ...) and a required
`reason`. An occurrence is allowed only when both its file and its text match; a private-store folder (`plans`, `scratch`,
`references`, `kb`, `findings`, `decisions`, `tools`, `bin`, `overlays`, ...) is never allowable and a phrase naming one is exit 2.
The report prints `ALLOWED <n> by entry <k>` and warns `STALE` for a phrase that matched nothing. Full rules:
`kb/LEAKS.md`.

## One false hit

A repository's private `.agents/leak-check.toml` lets one text through in one place with `[[allow]]`: `files` (a glob),
`class` (a built-in class, `personal marker` or an infra rule's id), `match` (the exact text) and `reason`. Paths into
the private store and credential rules can never be allowed. Full rules: `kb/LEAKS.md`.

## Co-author trailers, opt-in

Every attribution is a hit by default. A repository's private `.agents/leak-check.toml` may set
`allow_model_coauthor = true` to let a `Co-Authored-By:` trailer through; session trailers, session links and
"Generated with" footers stay hits. Nothing else turns it on. `kb/LEAKS.md` has the rule.

## History scan

`leak-check-history` (`skills/leak-check/leak_check_history.py`) scans the whole history of every repository under a directory, not the
working tree: every blob reachable from any ref, every commit message, every path any commit touched, and every author and committer.
It reads the same pattern file as `leak-check` and labels a hit in a commit someone else authored `UPSTREAM`, so a fork's own history
is not reported as the owner's. The owner's identities are the pattern file's optional `"ours"` list, else `git config user.name` and
`user.email`.

```bash
$AGENTS_PYTHON -I $ENGINEERING_OVERLAY_ROOT/skills/leak-check/leak_check_history.py ROOT [REPO_NAME] [BLOB_CAP] [--patterns FILE]
```

Exit 0: no repository has hits of its own. 1: at least one has. 3: no pattern file.

## Making it binding

`leak-check --gate REPO` also exits 1 when a class of pattern did not run (a missing pattern file or plans directory), which
otherwise reads as PASS. `leak-check --install-hook pre-push REPO` (or `pre-commit`) writes a git hook that runs the gate and
blocks the push or commit on a failure; `git push --no-verify` or `AGENTS_LEAK_CHECK_GATE=off` skips it, and the hook logs the
second. A hook it did not write is never replaced.
