---
name: workspace-review
description: Review of several related repositories together (an organization's or a workspace's projects and the libraries they share) — a repo-review of each, then the view across them — which library owns what, what is written twice, where pins and standards have drifted, what one project has that the others need, and what is missing for the next project. Records findings in the store of the repository each belongs to, proposals and owner decisions in a workspace review record, and plans on request. Use when asked for a workspace, organization, ecosystem, family or multi-project review. For one repository use repo-review.
---

# Workspace review

A periodic review of a set of repositories that depend on each other. It has two
layers:

1. **Each repository**, by the `repo-review` skill
   (`$ENGINEERING_OVERLAY_ROOT/skills/repo-review/SKILL.md`), unchanged.
2. **Across them**, which no single review can see. It answers:
   - Does each thing have one home, and is it the right one?
   - What is written more than once?
   - Do the repositories build on the same revisions, tools and standards?
   - What has one project solved that the others still need?
   - What is missing, so that the next project starts faster than the last?

It produces findings, proposals and owner decisions, and a **workspace review
record**. It changes no code. Plans come afterwards, only when asked.

Everything in `repo-review`'s "Ground rules" holds here. This skill adds what
follows from there being several repositories and, usually, several agents at work
in them.

## Arguments

- A list of repositories or a folder holding them sets the scope; the default is
  the workspace's own list (its `AGENTS.md`, or the repositories a workspace lock
  names).
- `cross-only`: skip layer 1 and use each repository's latest review record; say
  how old each one is.
- `plans`: after recording, also write plans (see "Plans").

## Ground rules, in addition

- **A repository's records are its own.** Find out how each repository takes
  findings before recording one: its `AGENTS.md`, or the agent working in it. Some
  take them as text and file them themselves. Never edit another agent's worktree.
- **A cross-repository proposal says what it takes away from each side** as well as
  what it adds. One that only adds is not ready.
- **The owner decides what crosses a boundary**: moving code between repositories,
  merging or archiving one, a name, a shared pin. Sessions agree or object; they do
  not decide. Quote the owner exactly when relaying a decision, and say that you
  are relaying.
- **Private stays private across a boundary.** The repositories may differ in who can
  read them. What goes into a public repository's code, issues or tracker-backed
  records names no private repository, consumer or path; the workspace record, which
  names them all, is private.
- **A count is a lead, not a finding.** A search across repositories says where to
  look. State what the search was and what it cannot see (tests counted, ignored
  folders, other languages).
- **Compare what is built, not what is checked out.** A library's checkout may be
  ahead of or behind the revision its consumers pin. Read a dependency's manifest
  at the pinned revision (`git show <rev>:<path>`), never at its working tree.
- **Corrections are part of the record.** A claim that a repository's own agent
  refutes is withdrawn in the record with the reason, and every recipient of the
  claim is told.

## 1. Orient

- List the repositories in scope and sort them: applications, libraries they
  share, tools and standards, and applications that will move onto the shared
  libraries later. For each: its stated goal, its `AGENTS.md`, its owner or the
  agent working in it, its open findings, live plans and decisions.
- Ask each working agent for a rundown: state, what is in flight, what it works
  around in a shared library, what it has measured, what it would read first. Ask
  how it wants findings delivered.
- Read the house rule on what a project may write for itself and what a shared
  library owns (for Rust, `$RUST_OVERLAY_ROOT/standards/base/DEPENDENCIES.md`).
  Every duplication finding cites it.
- Find the previous workspace review record and what changed since.
- State the planned scale (repositories, lenses, reviewers) before starting. A deep
  review of every repository is many times the cost of the cross-repository part:
  where recent review records exist, say so and offer `cross-only`.

## 2. Each repository

Run `repo-review` on each repository in scope, or, with `cross-only`, read its
latest review record. Each produces its own findings and record in its own store.
A repository with an agent at work is reviewed by that agent or with its
agreement; its builds run through its own gate or lane, never ad hoc.

## 3. Across the repositories

One pass per lens, over all repositories at once. Where the harness runs
subagents, give each lens to one reviewer with the scope list, the pinned commits
and `repo-review`'s "Reviewer brief".

| Lens | Asks |
| --- | --- |
| Dependency map | Who depends on whom, at which revision, in each language. Libraries pinned at more than one revision; pins that do not close (a consumer pins L and M, and L itself pins another M); patch or override blocks; branches tracked instead of revisions; forks; toolchain, SDK and shared-tool versions; repositories nothing depends on. Produce it with a script, read-only, and keep the script. |
| Ownership | For each capability used by two or more repositories (storage, configuration, links, sign-in, forms, process control, HTTP, parsing of addresses and dates): which library owns it by the house rule, and who writes it themselves anyway. Scope creep: a library doing what belongs to another; two libraries with the same job; a crate that only forwards. |
| Duplication | The same helper, type, protocol step or widget in several repositories. For each: the copies, which one has the most tests on real systems, the proposed home, and what each copy's owner must confirm before theirs is deleted. |
| Records together | Read every repository's open findings, plans and decisions side by side. The same gap reported independently; two plans solving one problem; a plan waiting on another repository's plan; a decision in one that contradicts a plan in another; stale plans. Name the critical path. |
| Consumers | What each application works around, wraps or copies from a shared library, and what each library's own queue already holds from them. A gap with two reporters outranks a gap with one. |
| Standards | Which repositories have drifted from the shared standards and shared tools, and which standard nobody follows (a finding against the standard, not the repositories). |
| Performance | Measurements each project already has, laid side by side: the same cost paid in several places, a fix one project made that the others have not. Local numbers are leads; say so. |
| User interface | Looks, tokens, components, localisation, tests of rendering: what each application built for itself, which is the fullest, what a shared package would hold. Rebuild and layout hot spots found by reading are marked `read-only` until measured. |
| Code health | Files and modules too large to review, compared across the repositories; build and test cost; flaky tests. A mechanism that worked in one (a ratchet, a gate, a check) that the others could adopt. |
| Migrations | For each application not yet on the shared libraries: what it has today, what it needs that the libraries lack, and a suggested order. What it has that is better than the shared version is a donor, not a debt. |
| Missing | What would make the next project faster: scaffolds, generators, galleries, benchmarks, a shared lock, a shared check. Each with who needs it and what it costs. |

**The Duplication and Ownership lenses have a higher bar.** A proposal to move
code names the home, the copies to delete, the tests that must pass unchanged over
the shared version, and the party who decides. When separate copies are right
(different constraints, a deliberate fork), record that under "Considered and
kept" with the reason.

## 4. Verify

- Each cross-repository claim is checked against the code at the pinned revision
  by a pass other than the one that raised it, or marked `read-only`.
- **Send each repository's agent the claims about its repository before recording
  them.** It confirms, corrects or refutes; its answer goes in the record. Expect
  corrections: a gate that already does what was proposed, a difference that is
  deliberate, a crate that looked unused and is a public kind.
- A proposal that moves something between repositories is sent to both sides.
- A completeness pass asks which repositories and lenses produced nothing, and why.

## 5. Record

### Where things go

- A finding about one repository goes to that repository, in the way it takes
  them (`repo-review`, "Where findings go"), with `--attr source=workspace-review`.
- A finding about a shared library goes to the library's store, naming every
  consumer that reported it.
- A proposal that spans repositories, and every owner decision, goes in the
  workspace review record, and a pointer to it in each affected repository.
- A pattern no standard covers goes to the user-level queue
  (`dotagents findings add -g ...`).

A finding uses `repo-review`'s format with two more lines:

```text
Also in:    <other repositories with the same defect or copy>
Home:       <the library that should own it, and who decides>
```

### The workspace review record

One record in the workspace's own store (the folder that holds the repositories,
or the workspace repository), `records add reviews <date>_workspace --body-file <file>`:

- the repositories in scope, each with the commit reviewed and its role;
- the dependency map's summary and the script that produced it;
- a coverage table: repository by lens, reviewed or not, findings raised;
- the shared themes: each with its reporters, its home and its state;
- the critical path: the few plans that most other work waits on;
- proposals, each with what it adds, what it takes away from each side, and cost;
- **owner decisions needed**, as one short list with what each costs, and, once
  given, the owner's exact words and the date;
- corrections received from the repositories' agents;
- **Considered and kept**, and refuted candidates, with reasons;
- what each repository's agent filed, declined or deferred;
- what was not reviewed, and why.

## 6. Report

Tell the owner, briefly: the answer to each of the five questions, the themes that
matter most, the critical path, the decisions that are theirs as one list, the
corrections, and where the records are. Tell each agent what concerns its
repository and what the owner decided. Offer plans; do not write them unasked.

## Plans

Only when asked, and as `repo-review` "Plans" says, with these additions:

- A plan lives in the store of the repository that will change. A change in a
  shared library and its adoption by each consumer are separate plans, linked;
  the consumer's plan names the library revision it waits for.
- A plan that touches several repositories has an inventory phase first, answered
  by each repository's agent, before any code moves.
- Plans written into another agent's store are `draft`, announced to that agent,
  and theirs from then on.
- `[decision]` items go to the owner as one list; plans that depend on one say
  which answer they assume.
