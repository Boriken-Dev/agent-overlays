# Flow: Plan Execution

Execute only plans with status `ready` or `executing`; `plans start` sets `executing`.
Do not re-plan, second-guess recorded decisions, or silently downgrade required work.

## Load Once

1. Read `$ENGINEERING_OVERLAY_ROOT/kb/MODELS.md`; resolve the exact
   `Executor: family/subrole` on the calling host's native lane (Codex/OpenAI,
   Claude/Anthropic, Gemini/Google). Verify callability, apply settings, and record
   host/provider/model before edits. A permitted fallback is a recorded deviation.
2. Read `$<LANG>_OVERLAY_ROOT/kb/<LANG>.md` if present; its environment commands
   override generic habits.
3. Read the project's `.agents/AGENTS.md` at the root and each intervening subtree
   (deeper wins); follow matching routing lines only.
4. Read the plan in full once (`plans show <name>`); after that,
   `plans next <name>` gives what the current step needs. For a sub-plan,
   read its parent first and the assigned sub-plan only; update both when a phase
   changes. **Reconcile before continuing**: fix Progress that disagrees with the
   working tree or git history, and close any finished plan still open with
   `plans status <name> done -m "<evidence>" --commit <sha>`.
5. **Check for another executor in this tree** before editing, and check your base
   if you are in a worktree: `$ENGINEERING_OVERLAY_ROOT/flows/PARALLEL.md`, which
   also covers fanning out, integrating and removing worktrees.

## Progress

`[ ]` pending, `[/]` active, `[x]` done, `[!]` blocked. Mark a phase `[/]` before
writing code and `[x]` right after, with a short outcome, one call each as the step
happens, never batched at the end:

```
plans start <name> <phase>
plans check <name> <phase> -m "<outcome>"
plans block <name> <phase> -m "<reason and the failed command>"
plans note  <name> -m "<fact learned, with its evidence>"
```

Where a `duho` skill script is served over MCP (`PLANS_MCP=stdio`), you may call
`plans.start`, `.check`, `.block` and `.note` instead of spawning a process
each. The box update is part of the step: code whose box is stale reads as drift.
Blockers keep their reason; continue independent items and never ask the user.
Record key decisions and deviations in Progress.

## Collateral

Before a phase counts as done, update in the same commit set as applicable: the
changelog, README, `.agents/AGENTS.md` notes, tests and examples; a public API
change also updates the shipped `AGENTS.md` header. Any run that commits or edits
public-facing text runs `leak-check <repo>`
(`$ENGINEERING_OVERLAY_ROOT/kb/LEAKS.md`) before handoff, not only at release.

## Verification

- Run the plan's literal commands and done-when checks; record actual results.
- A missing tool or import is `[!]` with the exact failed command, never an
  improvised install.
- Skipped tests are not passed: report skip counts and confirm targeted tests ran.
- A probe or test of code that does network I/O, when the plan allows loopback only,
  runs with `PYTHONPATH=$ENGINEERING_OVERLAY_ROOT/references/loopback_guard` (refuses
  any other address; `AGENTS_LOOPBACK_GUARD=off` lifts it).
- A step whose output feeds something else reads that output back the way the
  consumer will (its parser, its type) before reporting success.
- Never hand-write the serialised form of a type the codebase defines.
- Every image to be published is looked at, not sampled.
- A check that reports PASS is trusted only after it has been seen to FAIL on a
  planted bad case (a positive control).
- A test listens on `127.0.0.1` or `[::1]`, never on `0.0.0.0`, `[::]` or the machine's
  own address: on Windows each new build of a program that listens beyond loopback
  makes the firewall ask the person at the screen. A test that must listen wider is
  skipped on Windows, with that reason, and runs on Linux; never add a firewall rule
  or turn the prompt off. A browser test that needs a page the browser does not
  trust as local serves it on loopback under a made-up name only that browser maps
  (Chromium `--host-resolver-rules="MAP name.test 127.0.0.1"`, Firefox
  `network.dns.localDomains`).
- A headless browser plays sound through the real speakers. Launch Chromium-based
  browsers with `--mute-audio` and set Firefox's `media.volume_scale` preference to
  `0.0`, and say so in every executor brief that plays media.
- Performance claims need baseline and final evidence. Unrun checks are
  "implemented, unverified", never complete.

## Gates

- A branch's gate runs only the affected packages' tests: the packages that changed and
  those that depend on them (`affected = true` on a gate step, `gate affected` to see
  the list).
- Slow live, load or timing tests run only when their own code changed (`slow` on the
  step).
- A full run (`gate run --full`, `gate wsl --full`) happens once per merge batch,
  deploy or release, not per branch.

## Handoff

Run `records audit --since <the day the work began> <repo>` and settle what it reports
(`rules/ENGINEERING.md`, "Closing records"). Reconcile Progress with the working tree: existing code cannot remain `[ ]`; mark it
done, active with `uncommitted: <files>`, or blocked. Report changed files,
evidence, unverified items, dirty state and the resolved provider/model/settings.
Only when no blocker remains: `plans status <name> done -m "<evidence>" --commit <sha>`
(the commit pushed to the default branch; or `--owner`/`--moved-to`); work that waits on
the owner is `plans status <name> review`.
