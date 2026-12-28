"""Build slots and the machine-wide gate lock, shared by `build-slot` and `gate`.

A heavy build is a running cargo, rustc, Flutter test or Dart build or test (the names are configurable).
`Slot` lets a caller start one only while the machine has room for it (available memory, CPU load, free disk) and
fewer than a ceiling run; starts are serialised through a gate directory so two callers never take the same room.
`GateLock` is the lock that whole-workspace test runs share: a directory created with `mkdir`, with a `holder`
file inside saying whose it is.

State on disk, written the same way by every version of this tool, so old and new callers share it:

    <dir>/limit      one integer, read on every check (<dir> is $LOCALAPPDATA/build_slot, else ~/build_slot)
    <dir>/<setting>  one number, optional, read on every check: see `SETTINGS`
    <dir>/gate/pid   the gate directory and the pid of the caller that holds it
    <dir>/queue/<arrival ns>-<pid>
                     one per waiting caller, holding "<pid> <process start time, or ?>"; a caller of an earlier
                     version writes none and is not held back
    <lock>/holder    "<label> pid <pid> <UTC time>", removed before the lock directory; this tool adds a second
                     line, "native=<os.name> start=<process start time>", saying the pid is one of this system's

Standard library only.
"""

from __future__ import annotations

import csv
import ctypes
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_LIMIT = 8
DEFAULT_PROCESSES = ["cargo", "rustc", "flutter_tester", "dart build", "dart test", "dart compile"]
DEFAULT_MAX_WAIT = 7200
DEFAULT_EVERY = 10
DEFAULT_SETTLE = 20
DEFAULT_POLL = 5
DEFAULT_LOCK_EVERY = 20
#: A gate directory without a readable pid file is taken over after this many seconds.
GATE_STALE_SECONDS = 30
EXIT_NOT_STARTED = 127
TICKET = re.compile(r"\d{20}-(\d+)")
#: A caller marked to go first (`Slot.front`, or this variable set to 1) dates its ticket this much earlier, so it
#: sorts before every ordinary one and still by arrival among its kind. The gate marks its later steps: one gate runs
#: at a time and it already waited its turn, so its steps must not each go to the back while it holds the gate lock.
FRONT_VARIABLE = "BUILD_SLOT_FRONT"
FRONT_OFFSET_NS = 10 ** 18
#: How long removing a ticket is retried: Windows refuses while another caller is reading it.
TICKET_REMOVE_SECONDS = 2.0
#: What a heavy build needs before it may start: {name of the file in <dir>: (environment variable, default)}.
#: The variable wins over the file. `max_load` is in load units, one per busy core; its default is the core count,
#: and 9 tenths of it on Windows, where the measure is a short sample that cannot exceed the count.
SETTINGS: dict[str, tuple[str, float | None]] = {
    "per_build_gb": ("BUILD_SLOT_PER_BUILD_GB", 6.0),
    "floor_gb": ("BUILD_SLOT_FLOOR_GB", 8.0),
    "disk_floor_gb": ("BUILD_SLOT_DISK_FLOOR_GB", 20.0),
    "max_load": ("BUILD_SLOT_MAX_LOAD", None),
    "max_load_wait_s": ("BUILD_SLOT_MAX_LOAD_WAIT_S", 300.0),
}
GIB = 1024 ** 3


def base_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))


class SlotTimeout(Exception):
    def __init__(self, waited: int, builds: list[str], reasons: list[str] | None = None):
        super().__init__(f"no slot after {waited} s")
        self.waited = waited
        self.builds = builds
        self.reasons = list(reasons or [])


@dataclass(frozen=True)
class Resources:
    """What the machine has now; None where it cannot be measured, and then it holds nothing back."""

    memory_gb: float | None
    load: float | None
    cores: int
    disk_free_gb: float | None


def _memory_gb() -> float | None:
    """Memory a new process can have without swapping."""
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in
                    ("total", "available", "total_page", "avail_page", "total_virtual", "avail_virtual", "extended")]

            status = Status(length=ctypes.sizeof(Status))
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            # The commit left (avail_page) runs out before physical memory does when builds reserve more than
            # they touch, and a build that cannot commit fails outright.
            return min(status.available, status.avail_page) / GIB
        if sys.platform == "darwin":
            text = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=30).stdout
            page = int(re.search(r"page size of (\d+) bytes", text).group(1))
            free = sum(int(n) for n in re.findall(r"^Pages (?:free|inactive|speculative):\s+(\d+)", text, re.M))
            return free * page / GIB
        text = Path("/proc/meminfo").read_text(encoding="ascii", errors="replace")
        return int(re.search(r"^MemAvailable:\s+(\d+) kB", text, re.M).group(1)) * 1024 / GIB
    except (OSError, AttributeError, ValueError, subprocess.TimeoutExpired):
        return None


def _load(cores: int, sample: float = 0.5) -> float | None:
    """The 1-minute load average; on Windows, which keeps none, the cores busy over a short sample."""
    if os.name != "nt":
        try:
            return os.getloadavg()[0]
        except (OSError, AttributeError):
            return None

    def times() -> tuple[int, int] | None:
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value  # kernel time includes the idle time

    first = times()
    time.sleep(sample)
    second = times()
    if not first or not second or second[1] <= first[1]:
        return None
    return max(0.0, 1.0 - (second[0] - first[0]) / (second[1] - first[1])) * cores


def _disk_free_gb(path: Path) -> float | None:
    """Free space on the disk that holds `path`, which need not exist yet."""
    for folder in (path.absolute(), *path.absolute().parents):
        if folder.exists():
            try:
                return shutil.disk_usage(folder).free / GIB
            except OSError:
                return None
    return None


def measure(disk: Path) -> Resources:
    cores = os.cpu_count() or 1
    return Resources(memory_gb=_memory_gb(), load=_load(cores), cores=cores, disk_free_gb=_disk_free_gb(disk))


@dataclass
class SlotConfig:
    """`[build_slot]` of the machine file, defaults filled in."""

    dir: Path = field(default_factory=lambda: base_dir() / "build_slot")
    limit: int = DEFAULT_LIMIT
    processes: list[str] = field(default_factory=lambda: list(DEFAULT_PROCESSES))
    wsl: list[str] = field(default_factory=list)

    @classmethod
    def from_config(cls, config: Any) -> "SlotConfig":
        table = config.table("build_slot")
        made = cls()
        if "dir" in table:
            made.dir = Path(os.path.expandvars(os.path.expanduser(table["dir"])))
        made.limit = table.get("limit", made.limit)
        made.processes = list(table.get("processes", made.processes))
        made.wsl = list(table.get("wsl", made.wsl))
        return made

    @property
    def gate(self) -> Path:
        return self.dir / "gate"

    @property
    def queue(self) -> Path:
        return self.dir / "queue"

    @property
    def limit_file(self) -> Path:
        return self.dir / "limit"


def _names(processes: list[str]) -> dict[str, set[str]]:
    """{process name: the words one of which its command line must hold; empty: any}."""
    table: dict[str, set[str]] = {}
    unrestricted: set[str] = set()
    for entry in processes:
        name, *words = entry.lower().split()
        name = name.removesuffix(".exe")
        table.setdefault(name, set()).update(words)
        if not words:
            unrestricted.add(name)
    for name in unrestricted:
        table[name] = set()
    return table


def heavy_tops(rows: list[tuple[str, str, str, str]], processes: list[str]) -> list[tuple[str, str]]:
    """[(name, command line)] of the heavy builds in `rows` (pid, ppid, name, command line), a process tree
    counted once by its top process."""
    wanted = _names(processes)
    named = [(pid, ppid, name.lower().removesuffix(".exe"), line) for pid, ppid, name, line in rows]
    named = [row for row in named if row[2] in wanted]
    ids = {row[0] for row in named}
    tops = []
    for pid, ppid, name, line in named:
        if ppid in ids:
            continue
        words = wanted[name]
        if not words or any(word in line.lower() for word in words):
            tops.append((name, line))
    return tops


def parse_ps(text: str) -> list[tuple[str, str, str, str]]:
    """Rows of `ps -eo pid=,ppid=,comm=,args=`."""
    rows = []
    for line in text.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            rows.append((parts[0], parts[1], os.path.basename(parts[2]), parts[3] if len(parts) > 3 else ""))
    return rows


def _windows_rows(processes: list[str]) -> list[tuple[str, str, str, str]]:
    names = " OR ".join(f"Name='{name}.exe'" for name in _names(processes))
    done = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f'Get-CimInstance Win32_Process -Filter "{names}" '
         "| Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Csv -NoTypeInformation"],
        capture_output=True, text=True, timeout=60)
    return [(r["ProcessId"], r["ParentProcessId"], r["Name"], r["CommandLine"] or "")
            for r in csv.DictReader(io.StringIO(done.stdout))]


def local_builds(config: SlotConfig) -> list[str]:
    try:
        if os.name == "nt":
            rows = _windows_rows(config.processes)
        else:
            rows = parse_ps(subprocess.run(["ps", "-eo", "pid=,ppid=,comm=,args="], capture_output=True,
                                           text=True, timeout=60).stdout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    system = "windows" if os.name == "nt" else "local"
    return [f"{system} {name}: {line[:120]}" for name, line in heavy_tops(rows, config.processes)]


def wsl_builds(config: SlotConfig) -> list[str]:
    found: list[str] = []
    if os.name != "nt":
        return found
    for distro in config.wsl:
        try:
            done = subprocess.run(["wsl", "-d", distro, "--", "ps", "-eo", "pid=,ppid=,comm=,args="],
                                  capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        # When WSL itself fails, wsl.exe prints a UTF-16 error; only parsed process rows count.
        if done.returncode != 0:
            continue
        found += [f"wsl {distro} {name}: {line[:120]}"
                  for name, line in heavy_tops(parse_ps(done.stdout), config.processes)]
    return found


def _kernel32() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel


def alive(pid: int) -> bool:
    # os.kill(pid, 0) sends CTRL_C_EVENT on Windows, so ask the process table instead.
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    kernel = _kernel32()
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: it is there, and not ours to open
    code = ctypes.c_ulong()
    ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def process_start(pid: int) -> str | None:
    """When the process started, in the system's own units; None where that cannot be read. Two processes that
    had the same pid differ in it."""
    if os.name != "nt":
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            return stat.rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):
            return None
    kernel = _kernel32()
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    times = [ctypes.c_ulonglong() for _ in range(4)]
    ok = kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
    kernel.CloseHandle(handle)
    return str(times[0].value) if ok else None


def _ticket_dead(ticket: Path, pid: int) -> bool:
    """Whether the caller that wrote the ticket is gone, or the ticket itself is."""
    try:
        words = ticket.read_text(encoding="utf-8").split()
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError):
        words = []
    if not alive(pid):
        return True
    if len(words) < 2 or words[1] == "?":  # not yet written, or no start time here: the pid alone says
        return False
    started = process_start(pid)
    return started is not None and started != words[1]


def _remove_ticket(ticket: Path) -> None:
    deadline = time.monotonic() + TICKET_REMOVE_SECONDS
    while True:
        try:
            ticket.unlink(missing_ok=True)
            return
        except OSError:
            if time.monotonic() >= deadline:
                return
            time.sleep(0.01)


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


class Slot:
    """The room for a build, the gate and the wait loop. `lister` returns the running heavy builds, one string
    each; `measure` what the machine has, given the folder whose disk the build writes to."""

    def __init__(self, config: SlotConfig, *, lister: Callable[[], list[str]] | None = None,
                 say: Callable[[str], None] = _say, measure: Callable[[Path], Resources] = measure):
        self.config = config
        self.say = say
        self.measure = measure
        self.lister = lister or (lambda: local_builds(config) + wsl_builds(config))

    def limit(self, fixed: int | None) -> int:
        """`fixed`, else the limit file (read on every check, so a change reaches callers already waiting), else
        `[build_slot] limit`."""
        if fixed:
            return fixed
        try:
            return max(1, int(self.config.limit_file.read_text().strip()))
        except (OSError, ValueError):
            return self.config.limit

    def setting(self, name: str) -> float | None:
        """The variable, else the file in <dir> (read on every check), else the default of `SETTINGS`."""
        variable, default = SETTINGS[name]
        for read in (lambda: os.environ[variable], lambda: (self.config.dir / name).read_text()):
            try:
                return float(read().strip())
            except (KeyError, OSError, ValueError):
                pass
        return default

    def shortages(self, builds: list[str], limit: int | None, disk: Path, waited: float = 0.0) -> list[tuple[str, str]]:
        """Why a new heavy build may not start now, [(measure, what is short and by how much)]; [] when it may.
        A busy CPU only slows builds down, so it delays a start by `max_load_wait_s` at most (`waited` is how long
        this caller has waited); memory, disk and the ceiling hold for as long as they are short."""
        ceiling = self.limit(limit)
        if len(builds) >= ceiling:
            return [("count", "%d heavy builds running, ceiling %d" % (len(builds), ceiling))]
        now, short = self.measure(disk), []
        # With no other heavy build running, memory and CPU hold nothing back: waiting would not free them, and a
        # small machine (a CI runner) would wait forever.
        alone = not builds
        build, floor = self.setting("per_build_gb"), self.setting("floor_gb")
        if not alone and now.memory_gb is not None and now.memory_gb < build + floor:
            short.append(("memory", "memory short by %.1f GB (%.1f GB available, %g GB needed: %g for the build and "
                          "%g left free)" % (build + floor - now.memory_gb, now.memory_gb, build + floor, build, floor)))
        most = self.setting("max_load")
        if most is None:
            most = now.cores * (0.9 if os.name == "nt" else 1.0)
        patience = self.setting("max_load_wait_s")
        if not alone and now.load is not None and now.load >= most and (patience is None or waited < patience):
            short.append(("load", "CPU load %.1f is not below %.1f (%d cores)" % (now.load, most, now.cores)))
        least = self.setting("disk_floor_gb")
        if now.disk_free_gb is not None and now.disk_free_gb < least:
            short.append(("disk", "the disk of %s has %.1f GB free, %.1f GB short of the %g GB floor"
                          % (disk, now.disk_free_gb, least - now.disk_free_gb, least)))
        return short

    # -- the queue --------------------------------------------------------------------------------------------

    #: Whether this caller's tickets go to the front of the queue (see `FRONT_OFFSET_NS`).
    front = False

    def take_ticket(self) -> Path:
        """This caller's place in line: a file whose name sorts by arrival."""
        queue = self.config.queue
        queue.mkdir(parents=True, exist_ok=True)
        pid, arrived = os.getpid(), time.time_ns()
        if self.front or os.environ.get(FRONT_VARIABLE) == "1":
            arrived -= FRONT_OFFSET_NS
        line = f"{pid} {process_start(pid) or '?'}\n"
        while True:
            ticket = queue / f"{arrived:020d}-{pid}"
            try:
                with open(ticket, "x", encoding="utf-8", newline="") as file:
                    file.write(line)
                return ticket
            except FileExistsError:  # another thread of this process, in the same clock tick
                arrived += 1

    def ahead_of(self, ticket: Path) -> int:
        """How many live callers came before `ticket`'s; every dead caller's ticket seen is removed."""
        try:
            names = os.listdir(ticket.parent)
        except FileNotFoundError:
            return 0
        ahead = 0
        for name in names:
            found = TICKET.fullmatch(name)
            if not found or name == ticket.name:
                continue
            other = ticket.parent / name
            if _ticket_dead(other, int(found[1])):
                _remove_ticket(other)
            elif name < ticket.name:
                ahead += 1
        return ahead

    # -- the gate ---------------------------------------------------------------------------------------------

    def take_gate(self) -> bool:
        gate = self.config.gate
        gate.parent.mkdir(parents=True, exist_ok=True)
        try:
            gate.mkdir()
        except FileExistsError:
            try:
                holder = int((gate / "pid").read_text())
            except (OSError, ValueError):
                try:
                    stale = time.time() - gate.stat().st_mtime > GATE_STALE_SECONDS
                except OSError:
                    return False
                return self._take_over() if stale else False  # else: being written by its new holder
            return self._take_over() if not alive(holder) else False
        (gate / "pid").write_text(str(os.getpid()))
        return True

    def _take_over(self) -> bool:
        self.release_gate(force=True)
        return self.take_gate()

    def release_gate(self, force: bool = False) -> None:
        gate = self.config.gate
        try:
            if force or int((gate / "pid").read_text()) == os.getpid():
                (gate / "pid").unlink(missing_ok=True)
                gate.rmdir()
        except (OSError, ValueError):
            pass

    # -- waiting and running ----------------------------------------------------------------------------------

    def acquire(self, *, limit: int | None = None, command: bool = True, max_wait: int = DEFAULT_MAX_WAIT,
                every: float = DEFAULT_EVERY, disk: Path | None = None) -> list[str]:
        """Wait for room for a build and, when a command will follow, take the gate; the running builds seen last.
        `disk` is a folder on the disk the build writes to (default: $CARGO_TARGET_DIR, else the current one).
        Callers are admitted in the order they came: only the oldest one waiting is measured, so its lower limit or
        fuller disk holds back those behind it too. The gate is held only while there is room. Says why it waits
        once, and again when another measure is the short one or the number ahead changes. Raises `SlotTimeout`."""
        disk = Path(disk or os.environ.get("CARGO_TARGET_DIR") or Path.cwd())
        started = time.monotonic()
        deadline = started + max_wait
        gated = False
        said: list[str] = []
        ticket: Path | None = None
        try:
            ticket = self.take_ticket()
            while True:
                ahead = self.ahead_of(ticket)
                builds: list[str] = []
                if ahead:
                    short = [("queue", "%d caller%s ahead in the queue" % (ahead, "" if ahead == 1 else "s"))]
                else:
                    builds = self.lister()
                    short = self.shortages(builds, limit, disk, time.monotonic() - started)
                if not short and command:
                    gated = self.take_gate()
                    if gated:
                        builds = self.lister()
                        short = self.shortages(builds, limit, disk, time.monotonic() - started)
                        if not short:
                            self._held = True
                            gated = False
                            self.say("slot free: %d heavy build(s) running" % len(builds))
                            return builds
                        self.release_gate()
                        gated = False
                    else:
                        short = [("gate", "another caller holds the gate")]
                elif not short:
                    self.say("slot free: %d heavy build(s) running" % len(builds))
                    return builds
                reasons = [text for _, text in short]
                if time.monotonic() >= deadline:
                    raise SlotTimeout(max_wait, self.lister() if ahead else builds, reasons)
                kinds = [text if kind == "queue" else kind for kind, text in short]
                if kinds != said:
                    said = kinds
                    self.say("waiting: " + "; ".join(reasons))
                time.sleep(every)
        except BaseException:
            if gated:
                self.release_gate()
            raise
        finally:
            if ticket is not None:
                _remove_ticket(ticket)

    _held = False

    def settle(self, baseline: int, done: threading.Event | None = None, *, seconds: float = DEFAULT_SETTLE,
               poll: float = DEFAULT_POLL) -> None:
        """Keep the gate until the new build shows in the process count, `done` is set, or `seconds` pass; then
        release it."""
        try:
            end = time.monotonic() + seconds
            while time.monotonic() < end and not (done and done.is_set()) and len(self.lister()) <= baseline:
                if done is not None:
                    done.wait(poll)
                else:
                    time.sleep(poll)
        finally:
            self.release_gate()
            self._held = False

    def run(self, command: list[str], *, limit: int | None = None, max_wait: int = DEFAULT_MAX_WAIT,
            every: float = DEFAULT_EVERY, settle: float = DEFAULT_SETTLE, poll: float = DEFAULT_POLL,
            popen: Callable[..., subprocess.Popen] = subprocess.Popen, **popen_kwargs: Any) -> int:
        """Run `command` once there is room for it; its exit code. With no command, only wait for room (which two
        callers can both see free at once). 1 when no slot frees; 127, without queueing, when the command is not
        found."""
        program = None
        if command:
            # A bare name like `flutter` or `dart` is a .bat on Windows, which CreateProcess finds only by full path.
            program = shutil.which(command[0])
            if program is None:
                self.say("not found: %s" % command[0])
                return EXIT_NOT_STARTED
        try:
            builds = self.acquire(limit=limit, command=bool(command), max_wait=max_wait, every=every)
        except SlotTimeout as timeout:
            self.say("no slot after %d s; running:" % timeout.waited)
            for build in timeout.builds:
                self.say("  " + build)
            for reason in timeout.reasons:
                self.say("short: " + reason)
            return 1
        if not command:
            return 0
        try:
            child = popen([program] + command[1:], **popen_kwargs)
            finished = threading.Event()
            watcher = threading.Thread(target=self.settle, args=(len(builds), finished),
                                       kwargs={"seconds": settle, "poll": poll}, daemon=True)
            watcher.start()
            try:
                return child.wait()
            finally:
                finished.set()
                watcher.join()
        finally:
            if self._held:
                self.release_gate()
                self._held = False


# --- the gate lock ---------------------------------------------------------------------------------------------


def lock_path(config: Any) -> Path:
    """`[gate] lock` of the machine file (`$VAR` and `~` expanded), else a file beside the slot directory."""
    configured = config.get("gate", "lock")
    if configured:
        return Path(os.path.expandvars(os.path.expanduser(configured)))
    return base_dir() / "agent_gate.lock"


class GateLock:
    """A `mkdir` lock with a `holder` file, compatible with the shell scripts that took it before. A lock whose
    holder is no longer running is taken over."""

    def __init__(self, path: Path, label: str, *, every: float = DEFAULT_LOCK_EVERY,
                 say: Callable[[str], None] = _say):
        self.path, self.label, self.every, self.say = Path(path), label, every, say
        self.held = False
        self._warned = ""

    def _holder_lines(self) -> list[str]:
        try:
            return (self.path / "holder").read_text(encoding="utf-8").strip().splitlines()
        except (OSError, UnicodeDecodeError):
            return []

    def holder(self) -> str:
        lines = self._holder_lines()
        return lines[0] if lines else "(unknown)"

    def _dead_holder(self) -> str:
        """Why the holder is gone, or "" while it may be running (or no holder is written yet)."""
        lines = self._holder_lines()
        found = re.findall(r"\bpid (\d+)\b", lines[0]) if lines else []
        if not found:
            return ""
        pid = int(found[-1])
        mark = re.match(r"native=(\S+) start=(\S+)$", lines[1]) if len(lines) > 1 else None
        if mark and mark.group(1) != os.name:
            return ""  # another system's pid says nothing here
        if not alive(pid):
            if mark or os.name != "nt":
                return f"its holder ({lines[0]}) is not running"
            # Git Bash writes an MSYS pid, which no Windows process has while its shell still runs.
            if self._warned != lines[0]:
                self._warned = lines[0]
                self.say(f"the gate lock {self.path}: no Windows process {pid}; a shell script's MSYS pid looks "
                         f"the same, so check `ps -ef` in Git Bash and remove the lock if it is gone")
            return ""
        started = process_start(pid) if mark and mark.group(2) != "?" else None
        if started is not None and started != mark.group(2):
            return f"its holder ({lines[0]}) is not running (pid {pid} now belongs to another process)"
        return ""

    def _take_over(self) -> bool:
        """Remove a dead holder's lock. One caller at a time, and the holder is read again inside, so a caller
        that saw the old holder cannot remove the lock a new one has just made."""
        guard = Path(str(self.path) + ".takeover")
        try:
            guard.mkdir()
        except FileExistsError:
            try:
                if time.time() - guard.stat().st_mtime > GATE_STALE_SECONDS:
                    guard.rmdir()
            except OSError:
                pass
            return False
        try:
            reason = self._dead_holder()
            if not reason:
                return False
            self.say(f"the gate lock {self.path}: {reason}: taking it over")
            (self.path / "holder").unlink(missing_ok=True)
            self.path.rmdir()
            return True
        except OSError:
            return False
        finally:
            try:
                guard.rmdir()
            except OSError:
                pass

    def acquire(self, max_wait: float | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = None if max_wait is None else time.monotonic() + max_wait
        while True:
            try:
                self.path.mkdir()
                break
            except FileExistsError:
                if self._dead_holder() and self._take_over():
                    continue
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError(f"the gate lock {self.path} is held by {self.holder()}") from None
                self.say(f"waiting for the gate lock {self.path}: held by {self.holder()}")
                time.sleep(self.every)
        self.held = True
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        pid = os.getpid()
        (self.path / "holder").write_bytes(
            f"{self.label} pid {pid} {stamp}\nnative={os.name} start={process_start(pid) or '?'}\n".encode("utf-8"))

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        try:
            # The holder file goes first, or the next caller's rmdir fails and the lock stays.
            (self.path / "holder").unlink(missing_ok=True)
            self.path.rmdir()
        except OSError:
            pass

    def __enter__(self) -> "GateLock":
        self.acquire()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.release()
