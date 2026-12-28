"""The processes a system is running, for `build-slot`: what each is, how long it has run, the CPU time it has used
and, where it can be read, the folder it runs in. Windows is asked through the Win32 API, Linux and a WSL
distribution through /proc, another system through `ps`, which gives no CPU time here.

Standard library only.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable


@dataclass(frozen=True)
class Proc:
    """One process. `line` and `cwd` are read only for the names asked about; what cannot be read is None."""

    pid: int
    ppid: int
    name: str
    line: str = ""
    age: float | None = None       # seconds since it started
    cpu: float | None = None       # CPU seconds it has used
    started: int | None = None     # in the system's own units: tells two holders of one pid apart
    cwd: str | None = None


#: Whether a process of this name is one whose command line and folder are wanted.
Wanted = Callable[[str], bool]


def _every(name: str) -> bool:
    return True


# --- Linux and WSL -------------------------------------------------------------------------------------------

_STAT = re.compile(r"(\d+) \((.*)\) \S (.+)", re.S)
_CWD = re.compile(r"/proc/(\d+)/cwd -> (.*)$")
#: Prints, for `parse_dump`: the clock ticks a second, the uptime, every stat line, command line and folder link.
WSL_SCRIPT = ("getconf CLK_TCK; cat /proc/uptime; echo @stat; cat /proc/[0-9]*/stat 2>/dev/null; echo @args; "
              "ps -eo pid=,args=; echo @cwd; ls -l /proc/[0-9]*/cwd 2>/dev/null; exit 0")


def _from_stat(stats: Iterable[str], uptime: float, tick: float) -> dict[int, Proc]:
    """The processes of /proc/<pid>/stat texts. The CPU time includes the children already waited for."""
    found: dict[int, Proc] = {}
    for text in stats:
        match = _STAT.match(text.strip())
        fields = match[3].split() if match else []
        if len(fields) < 19:
            continue
        pid, started = int(match[1]), int(fields[18])
        found[pid] = Proc(pid, int(fields[0]), match[2], age=max(0.0, uptime - started / tick),
                          cpu=sum(int(x) for x in fields[10:14]) / tick, started=started)
    return found


def parse_dump(text: str, wanted: Wanted = _every) -> dict[int, Proc]:
    """The processes of what `WSL_SCRIPT` printed."""
    sections: dict[str, list[str]] = {"": []}
    current = sections[""]
    for line in text.splitlines():
        if line in ("@stat", "@args", "@cwd"):
            current = sections.setdefault(line, [])
        else:
            current.append(line)
    head = sections[""]
    if len(head) < 2:
        return {}
    found = _from_stat(sections.get("@stat", []), float(head[1].split()[0]), float(head[0]))
    lines = {int(pid): args for pid, _, args in (row.strip().partition(" ") for row in sections.get("@args", []))
             if pid.isdigit()}
    folders = {int(m[1]): m[2] for m in map(_CWD.search, sections.get("@cwd", [])) if m}
    for pid, process in found.items():
        if wanted(process.name):
            found[pid] = replace(process, line=lines.get(pid, "").strip(), cwd=folders.get(pid))
    return found


def wsl_processes(distro: str, wanted: Wanted = _every) -> dict[int, Proc]:
    done = subprocess.run(["wsl", "-d", distro, "--exec", "sh", "-c", WSL_SCRIPT], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)
    # When WSL itself fails, wsl.exe prints a UTF-16 error; only parsed process rows count.
    return parse_dump(done.stdout, wanted) if done.returncode == 0 else {}


def _linux_processes(wanted: Wanted) -> dict[int, Proc]:
    stats = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                stats.append(Path("/proc", name, "stat").read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass  # it has ended
    uptime = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
    found = _from_stat(stats, uptime, os.sysconf("SC_CLK_TCK"))
    for pid, process in found.items():
        if not wanted(process.name):
            continue
        line, folder = "", None
        try:
            line = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            folder = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            pass  # another user's, or ended
        found[pid] = replace(process, line=line, cwd=folder)
    return found


# --- another POSIX system ------------------------------------------------------------------------------------


def _clock_seconds(text: str) -> int:
    """`ps`'s `[[dd-]hh:]mm:ss`."""
    days, _, clock = text.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds + 86400 * int(days or 0)


def parse_ps_ages(text: str) -> dict[int, Proc]:
    """The processes of `ps -eo pid=,ppid=,etime=,comm=,args=`."""
    found: dict[int, Proc] = {}
    for line in text.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4 and parts[0].isdigit() and parts[1].isdigit():
            try:
                age = float(_clock_seconds(parts[2]))
            except ValueError:
                age = None
            found[int(parts[0])] = Proc(int(parts[0]), int(parts[1]), os.path.basename(parts[3]),
                                        parts[4] if len(parts) > 4 else "", age)
    return found


# --- Windows ---------------------------------------------------------------------------------------------------

_QUERY_LIMITED = 0x1000          # PROCESS_QUERY_LIMITED_INFORMATION
_QUERY_AND_READ = 0x400 | 0x10   # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
_EPOCH_AS_FILETIME = 116444736000000000


class _Entry(ctypes.Structure):
    """PROCESSENTRY32W."""

    _fields_ = [("size", ctypes.c_uint32), ("usage", ctypes.c_uint32), ("pid", ctypes.c_uint32),
                ("heap", ctypes.c_size_t), ("module", ctypes.c_uint32), ("threads", ctypes.c_uint32),
                ("ppid", ctypes.c_uint32), ("priority", ctypes.c_int32), ("flags", ctypes.c_uint32),
                ("name", ctypes.c_wchar * 260)]


def _windows_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    native = ctypes.WinDLL("ntdll")
    handle, pointer = ctypes.c_void_p, ctypes.c_void_p
    kernel.OpenProcess.restype = handle
    kernel.CreateToolhelp32Snapshot.restype = handle
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [handle, pointer]
    kernel.GetProcessTimes.argtypes = [handle] + [pointer] * 4
    kernel.ReadProcessMemory.argtypes = [handle, pointer, pointer, ctypes.c_size_t, pointer]
    kernel.CloseHandle.argtypes = [handle]
    native.NtQueryInformationProcess.argtypes = [handle, ctypes.c_int, pointer, ctypes.c_uint32, pointer]
    native.NtQueryInformationProcess.restype = ctypes.c_int32
    return kernel, native


def _command_line(kernel, native, pid: int) -> str:
    handle = kernel.OpenProcess(_QUERY_LIMITED, False, pid)
    if not handle:
        return ""
    try:
        # ProcessCommandLineInformation: a UNICODE_STRING whose text follows it in the buffer.
        buffer = ctypes.create_string_buffer(70000)
        if native.NtQueryInformationProcess(handle, 60, buffer, len(buffer), None) < 0:
            return ""
        length = ctypes.c_uint16.from_buffer(buffer).value
        address = ctypes.c_void_p.from_buffer(buffer, ctypes.sizeof(ctypes.c_void_p)).value
        return ctypes.wstring_at(address, length // 2) if address else ""
    finally:
        kernel.CloseHandle(handle)


def _folder(kernel, native, pid: int) -> str | None:
    """The process's current directory, from its environment block; only a 64-bit caller knows where that is."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    handle = kernel.OpenProcess(_QUERY_AND_READ, False, pid)
    if not handle:
        return None

    def read(address: int, size: int) -> bytes | None:
        buffer = ctypes.create_string_buffer(size)
        return buffer.raw if kernel.ReadProcessMemory(handle, address, buffer, size, None) else None

    try:
        basic = (ctypes.c_void_p * 6)()  # PROCESS_BASIC_INFORMATION; the second field is the PEB's address
        if native.NtQueryInformationProcess(handle, 0, basic, ctypes.sizeof(basic), None) < 0 or not basic[1]:
            return None
        parameters = read(basic[1] + 0x20, 8)  # PEB.ProcessParameters
        if not parameters:
            return None
        current = read(int.from_bytes(parameters, "little") + 0x38, 16)  # .CurrentDirectory, a UNICODE_STRING
        if not current:
            return None
        text = read(int.from_bytes(current[8:], "little"), int.from_bytes(current[:2], "little"))
        if not text:
            return None
        folder = text.decode("utf-16-le", "replace")
        return folder if folder.endswith(":\\") else folder.rstrip("\\")
    finally:
        kernel.CloseHandle(handle)


def _windows_processes(wanted: Wanted) -> dict[int, Proc]:
    kernel, native = _windows_api()
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    listed, entry = [], _Entry(size=ctypes.sizeof(_Entry))
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            listed.append((entry.pid, entry.ppid, entry.name))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    found: dict[int, Proc] = {}
    now = int(time.time() * 1e7) + _EPOCH_AS_FILETIME
    for pid, ppid, name in listed:
        age = cpu = started = None
        handle = kernel.OpenProcess(_QUERY_LIMITED, False, pid)
        if handle:
            times = [ctypes.c_uint64() for _ in range(4)]  # created, exited, kernel, user: 100 ns each
            if kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                started = times[0].value
                age = max(0.0, (now - started) / 1e7)
                cpu = (times[2].value + times[3].value) / 1e7
            kernel.CloseHandle(handle)
        line, folder = "", None
        if wanted(name):
            line, folder = _command_line(kernel, native, pid), _folder(kernel, native, pid)
        found[pid] = Proc(pid, ppid, name, line, age, cpu, started, folder)
    return found


# -----------------------------------------------------------------------------------------------------------------


def details(pid: int) -> tuple[str, str | None]:
    """(command line, folder) of one process of this system; ("", None) for what cannot be read."""
    try:
        if os.name == "nt":
            kernel, native = _windows_api()
            return _command_line(kernel, native, pid), _folder(kernel, native, pid)
        line = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        return line, os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return "", None


def local_processes(wanted: Wanted = _every) -> dict[int, Proc]:
    """This system's processes."""
    if os.name == "nt":
        return _windows_processes(wanted)
    if sys.platform.startswith("linux"):
        return _linux_processes(wanted)
    done = subprocess.run(["ps", "-eo", "pid=,ppid=,etime=,comm=,args="], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)
    return parse_ps_ages(done.stdout)
