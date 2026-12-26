---
name: plans
description: Manage engineering plans in status folders (draft, ready, review, executing, on-hold, completed) with YAML frontmatter, complex directory support, and SQL queries.
---

# plans

Use `plans` (`skills/plans/plans.py`) to create, query, inspect, step (`start`, `check -m`, `block -m`, `note -m`), edit, validate, and close plans without hand-editing progress checkboxes or reading entire plan files.

## Running

```bash
$AGENTS_PYTHON -I $ENGINEERING_OVERLAY_ROOT/skills/plans/plans.py --help
```

When the overlay's `[scripts]` launcher is on `PATH`, invoke `plans` directly.

`--dir` (after the verb) takes a plans folder, a project, or its `.agents` folder.

## Common forms

```bash
plans add NAME --status ready -t "Title" -e "role (model)" -p "First phase" -p "Second phase" -a owner=NAME
plans show NAME                                   # the whole plan; prefer a part:
plans show NAME --brief                           # frontmatter, title, progress lines only
plans show NAME --section facts                   # one section (progress, facts, phases, verification, reporting)
plans show NAME --phase 3                         # its progress line and its "### Phase 3" block
plans phases NAME [--open] [--format json]        # id, state, title of each phase
plans next NAME [--block]                         # the current phase (--block: only its block)
plans edit NAME --section facts --set "- text"    # replace ONLY that section (--set-file F for a file)
plans edit NAME --section facts --append "- a fact"   # --append-file F too
plans edit NAME [--section S] --replace "OLD TEXT=NEW TEXT"   # exact text, in the section if given
plans edit NAME --whole --body-file F             # the entire body; refused with --section, needs --whole
plans phase-add NAME "title" [--after N]          # progress line + block, renumbered (--after 0: first)
plans phase-rename NAME 2 "new title"
plans phase-remove NAME 2 [--force]               # --force to remove a checked phase
plans phase-split NAME 2 "part A" "part B"        # one combined box into several, renumbered
plans start NAME 2; plans check NAME 2 -m "evidence"; plans block NAME 2 -m "why"
plans note NAME -m "a fact"                       # into Known Facts & Context
plans note NAME --phase 2 -m "a note"             # under that phase's block
plans status NAME done -m "what was done" --commit SHA   # or --owner "their words" --date YYYY-MM-DD, or --moved-to
plans status NAME review                          # waiting on the owner
plans status NAME on-hold -m "what it waits for"
plans list                                        # open and done, with progress
plans query --select name,status,title,description --where "status='executing'"
```

- A `Status:` or `Executor:` line above the first `## ` (the old style) is moved into the frontmatter only when the one
  line is the whole value, and a status says no more than its word. A line that says more, or runs on, stays in the body
  as written. A frontmatter value running over several lines is never rewritten: writing is refused, naming the file.
- A sub-plan stays in its parent's folder. Closing or parking it (`plans status PARENT/SUB done ...`, `on-hold -m`) is
  recorded in its own frontmatter: it then shows `[done]` or `[on-hold]` and leaves the live list. A live status reopens
  it, and it shows its parent's.
- A file at the plans root (the old flat layout) is a plan only when it says so: a `status` or `executor`, or a
  `## Progress` section. Anything else there (a queue, notes) is left alone; `migrate` lists it under `ignored`.
- A complex plan is a folder: `README.md`, and each other `.md` in it is a sub-plan. Name an extra that is not one (a design note) with a leading `_` (`_design.md`), or `validate` fails it as a broken plan.
- `-p` takes one phase and repeats; several phases in one `-p` become a single checkbox.
- `--body` / `--body-file` replace the whole body (only with `--whole`, never with `--section`). Change a part with `--section S --set`, `--append` or `--replace`; an unknown section is an error that lists the plan's sections.
- Section text may not hold a `## ` line (it would start a section); `### ` and lower are fine. `phase-*` need plain numeric phase ids and Progress and the `### Phase` blocks in agreement (`plans validate`); a new or split phase gets a template block to fill.
- `query` columns: `name`, `status`, `folder`, `path`, `is_complex`, `extras_count`, `title`, `description`, plus the frontmatter attributes; there is no modified time.

## Closing

`done` is refused without evidence, recorded in the frontmatter, the `outcome` and a `## Resolution` section:

- `--commit SHA` (repeatable): after `git fetch origin`, each must be an id (not a branch or tag name) reachable from
  origin's default branch of the project that holds `.agents/` (`--repo DIR` names another). A failed fetch refuses;
  `--offline` checks the refs already fetched and records that.
- `--owner "<quote>" --date YYYY-MM-DD`: the owner's words, stored verbatim.
- `--moved-to <record path or repo:name>`: a record that exists and is open or done. `repo:name` is looked up in the
  `.agents/` of the sibling repository `repo`.

Open progress boxes refuse `done` unless `--owner` is given; `--force` needs `--owner` too. A record that names macOS,
Linux desktop, Windows, Android or Waydroid, iOS, a device, a live, real or production server or service, or CI (a plain
word match over its text, earlier resolutions aside) needs `--verified "<where it ran>"` with `--commit`.
`--verified` also answers a name that is only incidental.


Run `plans migrate --dir DIR`, `dotagents findings migrate` and `decisions migrate --dir DIR` (each takes `--dry-run`), then check:

- `plans migrate` reports under `skipped`, and leaves untouched, a plan whose status is not one of the words or whose
  frontmatter it could not rewrite whole.
- `plans migrate` reads the status from the old body line, files each plan under `plans/<status>/`, merges a complex plan's parent into its `README.md` and removes `INDEX.md`. A plan already in `completed/` is a record of the past and is left byte for byte as it is (only a legacy `<name>.md` with a `<name>/` directory beside it is moved into `<name>/README.md`). Afterwards a plan that was `executing` with nothing running is still `executing`: set it with `plans status NAME ready -m ...`.
- `dotagents findings migrate` moves flat files to `active/`, requotes values and removes the `name:` and `status:` lines from every finding's frontmatter (the file name and the folder say them), keeping each file's line endings; `findings add` and `done` no longer write them.
- `decisions migrate` drops `id`, `name`, `title` and `status` from the frontmatter itself.
- References to the old paths (`plans/NAME.md`, `findings/SLUG.md`, `INDEX.md`) in notes and other plans are not rewritten; grep for them.
- `plans validate NAME` checks one plan; with no name it checks every plan and prints `N plans, M with problems` (exit 1 if any). A placeholder is unfilled only when it is one the plan template leaves (`<fact>`, `<paths>`, `<signatures, hints, defaults…>`, `<one line>`, `<observable check>`, `<command>`) or a line that is nothing but one `<…>`; angle brackets in prose, quotes or code spans are not.
