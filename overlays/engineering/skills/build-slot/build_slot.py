"""`build-slot` -- run a heavy build only while this machine has room for it.

    build-slot [--limit N] [--max-wait S] [--every S] [--settle S] -- CMD...
    build-slot --status [--json]

A heavy build is a running cargo, rustc, Flutter test or Dart build or test; `[build_slot] processes` in
`~/.agents/agent-tools.local.toml` changes the names, and `wsl = [distro, ...]` counts them inside those WSL
distributions too (Windows). Pass the build after `--`; with no command it only waits for a slot, which two
callers can both see free at once. One that has run for over ten minutes and uses no CPU between two samples is idle
and not counted (Windows, Linux and WSL).

A new heavy build is admitted only while all of these hold, checked every few seconds:

- available memory is at least a reserve for the build plus a floor left free (6 GB + 8 GB);
- the CPU load is below the core count (Windows: a short sample, below 9 tenths of the cores);
- the disk the build writes to (`$CARGO_TARGET_DIR`, else the current directory) has 20 GB free;
- fewer heavy builds run than the ceiling.

Callers that wait are admitted in the order they came (a ticket each in `<dir>/queue`): only the oldest one is
checked against these, so its own lower `--limit` or fuller disk holds back those behind it too.

Each number is an environment variable or a file holding it in `<dir>`, the variable winning:
`BUILD_SLOT_PER_BUILD_GB` / `per_build_gb`, `BUILD_SLOT_FLOOR_GB` / `floor_gb`,
`BUILD_SLOT_COMMIT_FLOOR_GB` / `commit_floor_gb`, `BUILD_SLOT_DISK_FLOOR_GB` / `disk_floor_gb`,
`BUILD_SLOT_MAX_LOAD` / `max_load` (busy cores). The ceiling is `--limit`, else the one integer
in `<dir>/limit`, else `[build_slot] limit`, else 8. Files are read on every check, so a change reaches callers
already waiting. `<dir>` is `$LOCALAPPDATA/build_slot` (else `~/build_slot`), or `[build_slot] dir`. While it
waits it says which measure is short and by how much.

Starts are serialised through one machine-wide gate (the directory `<dir>/gate`, holding a `pid` file), held from
the check until the new build shows in the process count or `--settle` seconds pass, so two callers never take
the same room. A gate whose holder has exited is taken over. Nothing else is ever stopped.

The command's exit code is returned and only its output goes to stdout: this command's own lines go to stderr.
Exit 1, running nothing, when there is no room within `--max-wait` (it prints what runs and what is short); 127, at once
and without queueing, when the command cannot be found. The state files are the ones earlier `build_slot.py` scripts wrote, so old and new
callers share one limit and one gate.

`--status` runs nothing, takes no slot and no lock and answers in a second or two: the heavy builds running (pid,
program, how long, folder where it can be read, the WSL ones too; an idle one is marked), who waits, in order and since
when, and what a new build is short of now. `--json` gives the same as data.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from duho import Cmd, LoggingArgs

def _resolve_lib_dir() -> Path:
    import os
    for env_key in ("ENGINEERING_OVERLAY_ROOT", "AOS_OVERLAY_ROOT"):
        val = os.environ.get(env_key)
        if val and (Path(val) / "lib" / "python").is_dir():
            return Path(val) / "lib" / "python"
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "lib" / "python"
        if candidate.is_dir():
            return candidate
    return here.parents[2] / "lib" / "python"


_LIB = _resolve_lib_dir()
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import _slots  # noqa: E402
import agent_tools  # noqa: E402


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    total = int(seconds)
    days, hours, minutes = total // 86400, total // 3600 % 24, total // 60 % 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {total % 60}s" if minutes else f"{total}s"


def describe(found: dict) -> str:
    """The text of `--status`."""
    builds, idle = found["builds"], sum(b["idle"] for b in found["builds"])
    lines = [f"heavy builds: {len(builds) - idle} counted, ceiling {found['ceiling']}"
             + (f", {idle} idle" if idle else "")]
    for build in builds:
        lines.append("  %s %s  pid %d  %s  %s%s" % (
            build["system"], build["name"], build["pid"], _duration(build["seconds"]),
            build["folder"] or "(folder unknown)", "  idle, not counted" if build["idle"] else ""))
        lines.append("      " + build["command"][:160])
    waiting = found["waiting"]
    lines.append(f"waiting: {len(waiting)}, in order" if waiting else "waiting: nobody")
    for place, caller in enumerate(waiting, 1):
        lines.append("  %d. pid %d  since %s (%s)%s  %s" % (
            place, caller["pid"], caller["since"], _duration(caller["seconds"]),
            "  first in line" if caller["front"] else "", caller["folder"] or "(folder unknown)"))
        if caller["command"]:
            lines.append("      " + caller["command"][:160])
    short = found["short"]
    lines.append("a new build is short of:" if short else "a new build is short of nothing")
    lines += ["  " + entry["text"] for entry in short]
    m = found["measures"]

    def number(value: float | None, unit: str) -> str:
        return "not measured" if value is None else f"{value:.1f}{unit}"

    lines.append(f"memory {number(m['memory_gb'], ' GB')} available, {m['memory_needed_gb']:g} GB needed")
    if m["commit_gb"] is not None:
        lines.append(f"commit {number(m['commit_gb'], ' GB')} left (Windows), {m['commit_needed_gb']:g} GB needed")
    lines.append(f"CPU load {number(m['load'], '')}, limit {m['load_limit']:.1f} ({m['cores']} cores)")
    lines.append(f"disk {number(m['disk_free_gb'], ' GB')} free, {m['disk_floor_gb']:g} GB floor ({m['disk']})")
    return "\n".join(lines)


class BuildSlot(LoggingArgs, Cmd):
    """Run a heavy build once a slot is free; return its exit code."""

    _parsername_ = "build-slot"

    command: "list[str]" = []
    "The command and its arguments, after a literal --. Empty: only wait for a slot."
    ("command",)

    limit: int = 0
    "The most heavy builds that may run, however much room there is (default: the limit file, else 8)."
    ("--limit",)

    max_wait: int = _slots.DEFAULT_MAX_WAIT
    "Seconds to wait for a slot before giving up with exit 1."
    ("--max-wait",)

    every: float = _slots.DEFAULT_EVERY
    "Seconds between checks while waiting."
    ("--every",)

    settle: float = _slots.DEFAULT_SETTLE
    "Seconds the gate is held after a start, unless the new build shows sooner."
    ("--settle",)

    status: bool = False
    "Run nothing and take no slot: show the running builds, who waits and what a new build is short of."
    ("--status",)

    as_json: bool = False
    "With --status, print it as JSON."
    ("--json",)

    def __call__(self) -> int:
        cmd = list(self.command) or list(getattr(self, "_passthrough_", None) or [])
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        try:
            config = agent_tools.load(None)
        except agent_tools.ConfigError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        slot = _slots.Slot(_slots.SlotConfig.from_config(config))
        if self.status:
            found = slot.status(limit=self.limit or None)
            print(json.dumps(found, indent=2) if self.as_json else describe(found))
            return 0
        return slot.run(cmd, limit=self.limit or None, max_wait=self.max_wait, every=self.every,
                        settle=self.settle)


if __name__ == "__main__":
    from duho import main as _duho_main

    raise SystemExit(_duho_main(BuildSlot))
