# Leak scan

What must never reach a public repository, and the tool that looks for it.

## What a leak is

Text in a tracked file, or in a commit message, that points a reader at
something they cannot open or that identifies what is private:

- a path into the private notes directory;
- a plan, by name (with or without `.md`), by phase or by label (`Plan <n>`,
  `Decision <n>`, `Design Q<n>`, a "parent plan" or "sub-plan" pointed at); a finding; a decision, by id. A plan name
  the repository itself uses (a file, directory or definition) counts only with `.md`;
- a user name, a home-directory path, a private repository's name;
- internal infrastructure: host names, private address ranges, test accounts,
  credentials, management endpoints;
- agent attribution in a commit message: a co-author trailer naming an
  assistant, a session trailer, a session link, a "generated with" footer.

The writing rule behind the first two is
`$ENGINEERING_OVERLAY_ROOT/kb/COMMENTS.md`. This file is the check.

## Running it

```bash
leak-check <repo>
leak-check <repo> --commits-only
leak-check <repo> --full          # also audit pushed commit messages
```

It scans the working tree — tracked and untracked, ignore rules honoured,
since a file just written is where a new leak is likeliest — and commit
messages: every one for attribution trailers, and the commits not yet pushed
for the tree's patterns too (notes paths, phase labels, decision ids, plan
names). A pushed message can only be fixed by rewriting history, so `--full`
(alias `--all`) is the audit that checks every commit. `--commits-only` skips
the tree, for a repository that tracks text about the private notes on purpose.

The file versions the unpushed commits add or change are scanned like the tree, and a hit names the commit: a leak
fixed by a later commit is still pushed, so fix it by rewriting that commit. The installed pre-push hook also scans
what git says it is pushing (`--pushed`), a branch other than the checked-out one included.

**Judge it by its exit code**: 0 pass, 1 hits, 2 usage, 3 it could not check.
Read the header it prints: it names how files were enumerated and how many
patterns of each class were loaded. A class that did not run is reported as
`INCOMPLETE` in the verdict, never as a pass. Do not pipe it through `tail`;
the pipe returns tail's status and the verdict is lost.

A hit is judged, not obeyed: fix the file, or accept it knowingly. A
repository whose subject is the private notes themselves will always have
path hits.

### What is not a hit

- The repository's own name: its top-level directory's name and the package
  name its `pyproject.toml`, `Cargo.toml` or `package.json` declares are
  blanked before personal markers are matched. The header counts them and
  never prints them.
- A packaging manifest keeping the private directory out: a quoted entry that
  is only a `.agents` path pattern in `pyproject.toml`, `Cargo.toml` or
  `package.json`, and a `prune`/`exclude` line in `MANIFEST.in`. Any other
  mention in those files is still a hit.

### The agent store is refused

The store itself, anything inside it and any checkout of its repository are
private by design and ship nowhere. Scanning one is exit 3, with the reason.

### Plan names

They are read from the nearest `.agents/plans/` at or above the repository (`--plans` names another), every status folder
included: a plan file by its name, a `plans/<status>/<name>/README.md` by its folder's. A linked worktree has no
`.agents/`, so it looks at its main checkout before the folders above itself.

### Exemptions for one repository

A repository that cites its own private labels on purpose can say so in
`<repo>/.agents/leak-check.toml`, which never ships:

```toml
exempt = ["decision id", "plan label"]
```

The classes are `.agents path`, `'Phase N'`, `decision id`, `plan basename`
and `plan label`; any other name is a usage error. Personal markers,
infrastructure rules and attribution trailers cannot be exempted. Exempted
hits, in files and in commit messages, leave the verdict and are still
counted, one `EXEMPT <file>: N <class>` line per file.

`.agents/` is untracked, so a worktree takes the main checkout's file, as does any scan with `AGENTS_PROJECT_ROOT`
naming another checkout of the same repository. Another project's file is never used.

One attribution policy is a separate, explicit opt-in in the same file:

```toml
allow_model_coauthor = true
```

A `Co-Authored-By:` trailer is then not a hit unless its own line carries the word
"session". A `*-Session:` trailer, a session link and a "Generated with" footer are
hits whatever the option says. Absent or `false`, every attribution is a hit.

### One text in one place that is not a leak

Public data can read like a private word: a service's name in a copy of a registry, a plan-like label that names an
operating system. An exemption would drop the whole class, so the same private file takes `[[allow]]` entries:

```toml
[[allow]]
files  = "data/**"                 # one glob (`**` crosses directories, `*` does not)
class  = "plan label"              # a built-in class, "personal marker", or an infra rule's id
match  = "Plan N"                  # the exact text of the hit, here with N for the number
reason = "the registry's own text" # required
```

- Only that text, of that class, in those files is let through; every other text on the same line is still looked at.
  For `.agents path` the text is `.agents` or `.agents/<one name>`.
- The built-in classes are those of `exempt`, and `personal marker`. A commit message has no file, so no entry covers it.
- The report prints `ALLOWED <n> by leak-check.toml entry <k>: <reason>` and warns `STALE` for an entry that matched
  nothing.
- A path into the private store is never allowed, and nor is a credential: an infra rule that says
  `"credential": true`, or whose id holds `credential`, `password`, `secret`, `token` or `key` (in any case), can be
  named by no entry. A malformed or refused entry is exit 2.

### A repository that implements the public `.agents` convention

Some repositories read or describe an agent's project folder (`.agents/skills`, `.agents/AGENTS.md`,
`.agents/AGENTS.local.md`, `.agents/mcp_config.json`, `.agents/hooks.json`) in their source, tests, vectors and docs. Dozens
of standing hits would hide a real private path, so such a repository commits `.leak-check-allow` at its root. It is TOML,
committed (unlike `.agents/leak-check.toml`) so a reviewer sees the allowance, and each entry carries a reason:

```toml
[[allow]]
files   = ["src/**", "tests/**", "docs/guide.md"]
phrases = [".agents", ".agents/skills", ".agents/AGENTS.md"]
reason  = "the program discovers a project's skills and AGENTS.md in its .agents folder"
```

- An occurrence is allowed only when its file matches a `files` glob (`**` crosses directories, `*` does not) AND its text, `.agents`
  plus the one name after it, equals a listed phrase. `.agents` alone allows the bare folder name.
- The private store is never allowable, in any file: `plans`, `scratch`, `references`, `kb`, `findings`, `decisions`, `tools`,
  `bin`, `overlays` (and `reviews`, `assets`, `flows`, `ideas`, `research`, `notes`, `TODO`), or a `.agents/` followed by a
  glob or brace. A phrase naming one, an entry with no `files`, `phrases` or `reason`, or a phrase that is not `.agents` or
  `.agents/<name>` is exit 2. A line with one allowed and one private occurrence is still a hit.
- Nothing is silent: the report prints `ALLOWED <n> by entry <k>: <reason>` and warns `STALE` for each phrase that matched
  nothing, so an allowance that outlives its code is noticed. A commit message has no file, so there the listed
  phrases alone decide.
- A fixture that names a private folder (`.agents/kb` as a test directory) is a hit; rename the fixture rather than allow it.

## When

- before every handoff that commits or edits public-facing text;
- before every push to a public remote — CI is too late, the commit is
  already public;
- before a release tag, as the last gate, not the only one.

## The machine-local pattern file

The built-in patterns know the shapes: note paths, phase phrasing, decision
ids, plan file names, attribution trailers. They cannot know your names.
Those go in `audit_patterns.local.json` in the agent store
(`$AGENTS_AUDIT_PATTERNS` or `--patterns` point elsewhere):

```json
{
  "personal": ["<user name>", "<private repository name>"],
  "public_allowlist": ["https://github.com/<published org>"],
  "infra": [
    {"id": "lab-host",
     "why": "internal host names",
     "regex": "(?<![0-9A-Za-z_])(?:buildhost|labsrv)(?![0-9A-Za-z_])",
     "ignorecase": true}
  ]
}
```

- `*.local.*` keeps the file out of every repository. It is never committed
  and never copied into shared configuration.
- A rule that finds credentials says `"credential": true` (or has `credential`, `password`, `secret`, `token` or `key`
  in its id): no `[[allow]]` entry can let its hits through.
- An `infra` regex needs explicit boundaries and should match only what is
  yours: a rule that fires on ordinary words or on documentation address
  ranges gets ignored, and then it protects nothing.
- An allowlist entry is a rule that always says yes. When an allowlisted
  value turns out to identify something private, change the value; do not
  keep exempting it.
- Test each rule both ways: text it must match, and ordinary text it must
  not.

## A tree that ships nowhere

Workspace machinery with no consumer declares it with a
`.leak-check-ships-nowhere` file at its root:

```text
ships: nowhere
reason: <why nothing here reaches a consumer>
```

The tool refuses the marker when the tree has a git remote or a packaging
manifest, so it cannot silence a tree that ships. An honoured marker still
prints every hit.

## History, and what a scanner refuses

`leak-check` reads the working tree and commit messages. `leak-check-history ROOT` reads every blob, message, path and identity in the
full history of each repository under ROOT, with the same pattern file (`skills/leak-check/SKILL.md`). `blob-scan <repo>` looks for
files a malware or archive scanner may refuse in any ref; a repository that adopted the shared `tools/build.py` has `build.py scan`
instead (`skills/blob-scan/SKILL.md` says how they differ).

## What the scan does not cover

- **Pushed history.** It reads the working tree, commit messages and every file
  version the unpushed commits add, not what is already on a remote. A leak
  removed from the tree is still in every clone.
- **Identity.** A commit's author and committer fields are not checked.
  Verify `git config user.name` and `user.email` before the first commit in
  a repository.
- **What a pattern cannot express.** A hardware serial or a ticket number
  looks like any other token. Add such values as literals.

## Making it a test

A repository can enforce its own label shapes in its suite: a test that lists
the tracked files, scans them for the project's private label patterns, and
fails naming each `path:line`. Pair it with a test that plants one offender
per pattern, assembled from pieces at run time so the test file does not
contain them, so that loosening a pattern fails the suite.
