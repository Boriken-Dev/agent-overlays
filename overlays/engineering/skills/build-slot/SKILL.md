---
name: build-slot
description: Admit a heavy build (cargo, rustc, flutter_tester, dart) only while the machine has the memory, CPU and disk for it, across sessions.
---

# build-slot

Use `build-slot` (`skills/build-slot/build_slot.py`) before every heavy compilation or test suite: it waits until the machine has room for one more, then runs it. Do not count processes yourself.

```bash
build-slot -- cargo test --workspace
```

## Running

```bash
$AGENTS_PYTHON -I $ENGINEERING_OVERLAY_ROOT/skills/build-slot/build_slot.py --help
```

When the overlay's `[scripts]` launcher is on `PATH`, invoke `build-slot` directly.

To see why a build waits, without joining the queue: `build-slot --status` (`--json` for data) lists the running
builds, who waits and since when, and what a new build is short of.

## When a build is admitted

A heavy build over ten minutes old whose process tree uses no CPU between two samples is idle and takes no slot
(Windows, Linux, WSL).

Callers waiting on one machine are admitted first come, first served (a ticket each in `<dir>/queue/`): only the oldest
is measured, so its own lower `--limit` or fuller disk holds back those behind it too.

| Measure | Needed | Variable, or file in `<dir>` |
| --- | --- | --- |
| available memory | the build's reserve (6 GB) plus the floor left free (8 GB) | `BUILD_SLOT_PER_BUILD_GB` / `per_build_gb`, `BUILD_SLOT_FLOOR_GB` / `floor_gb` |
| Windows: the commit left (what it can still promise to processes) | the build's reserve plus 4 GB where Windows sizes the page file, which then grows as the limit nears; else plus the memory floor | `BUILD_SLOT_COMMIT_FLOOR_GB` / `commit_floor_gb` |
| CPU load | below the core count (Windows: 9 tenths of it, over a half-second sample), for the first 300 s of a wait only: a busy CPU slows builds, it does not break them | `BUILD_SLOT_MAX_LOAD` / `max_load`, `BUILD_SLOT_MAX_LOAD_WAIT_S` / `max_load_wait_s` |
| free disk where the build writes | 20 GB | `BUILD_SLOT_DISK_FLOOR_GB` / `disk_floor_gb` |
| heavy builds running | fewer than the ceiling (8) | `--limit`, `limit` |

`<dir>` is `$LOCALAPPDATA/build_slot` (else `~/build_slot`). A variable wins over its file; files are read on every check,
so a change reaches callers already waiting. While it waits it prints which measure is short and by how much, once, and
again when another one is. A measure the system does not give holds nothing back. With no other heavy build
running, memory and CPU hold nothing back either (waiting would not free them), so a machine smaller than the
defaults, a hosted CI runner say, still runs its builds one at a time; the disk floor always holds.
