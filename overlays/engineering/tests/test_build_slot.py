"""`build-slot`: a heavy build starts only while a slot is free, and the limit file, the gate directory and
the lock directory are the ones the earlier `build_slot.py` script and the shell gates used, so old and new
callers can run at the same time."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from tools_env import no_machine_agent_files  # noqa: F401  (an autouse fixture)

import _procs
import _slots

duho = pytest.importorskip("duho")

MODULE = Path(__file__).resolve().parents[1] / "skills" / "build-slot" / "build_slot.py"
_spec = importlib.util.spec_from_file_location("build_slot_cmd", MODULE)
build_slot = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = build_slot
_spec.loader.exec_module(build_slot)

# The gate protocol of the earlier script, verbatim in behaviour: `mkdir <dir>/gate`, a `pid` file, takeover of a
# gate whose holder exited, release only by the pid that wrote it. `hold` takes it and sleeps; `leave` takes it and
# exits without releasing; `try` takes it once and says whether it did.
LEGACY = '''
import ctypes, os, pathlib, sys, time
GATE = pathlib.Path(os.environ.get("LOCALAPPDATA", str(pathlib.Path.home()))) / "build_slot" / "gate"

def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(ok) and code.value == 259

def take_gate():
    GATE.parent.mkdir(parents=True, exist_ok=True)
    try:
        GATE.mkdir()
    except FileExistsError:
        try:
            holder = int((GATE / "pid").read_text())
        except (OSError, ValueError):
            if time.time() - GATE.stat().st_mtime > 30:
                return take_over()
            return False
        return take_over() if not alive(holder) else False
    (GATE / "pid").write_text(str(os.getpid()))
    return True

def take_over():
    release_gate(force=True)
    return take_gate()

def release_gate(force=False):
    try:
        if force or int((GATE / "pid").read_text()) == os.getpid():
            (GATE / "pid").unlink(missing_ok=True)
            GATE.rmdir()
    except (OSError, ValueError):
        pass

mode = sys.argv[1]
if mode == "try":
    got = take_gate()
    print("took" if got else "busy", flush=True)
    release_gate()
elif mode == "hold":
    assert take_gate()
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
    release_gate()
elif mode == "leave":
    assert take_gate()
    print("left", flush=True)
'''


@pytest.fixture
def slot_dir(tmp_path):
    return tmp_path / "localappdata" / "build_slot"


@pytest.fixture
def legacy(tmp_path):
    path = tmp_path / "legacy_gate.py"
    path.write_text(LEGACY, encoding="utf-8")
    return path


def legacy_run(legacy, *argv, wait=True):
    env = dict(os.environ)  # LOCALAPPDATA is the test's, from conftest
    proc = subprocess.Popen([sys.executable, str(legacy), *argv], stdout=subprocess.PIPE, text=True, env=env)
    if wait:
        out, _ = proc.communicate(timeout=60)
        return out.strip()
    assert proc.stdout.readline().strip() in ("held", "left")
    return proc


def make_slot(builds=None, **kw):
    config = _slots.SlotConfig(**kw)
    messages = []
    slot = _slots.Slot(config, lister=(lambda: list(builds)) if builds is not None else (lambda: []),
                       say=messages.append)
    return slot, messages


# --- which processes are heavy ---------------------------------------------------------------------------------

DEFAULTS = list(_slots.DEFAULT_PROCESSES)


def rows(*items):
    return [(str(pid), str(ppid), name, line) for pid, ppid, name, line in items]


def test_a_process_tree_counts_once_by_its_top_process():
    found = _slots.heavy_tops(rows((1, 0, "cargo.exe", "cargo test"), (2, 1, "cargo.exe", "cargo-real test"),
                                   (3, 2, "rustc.exe", "rustc x")), DEFAULTS)
    assert found == [("cargo", "cargo test")]


def test_dart_counts_only_for_a_test_build_or_compile():
    found = _slots.heavy_tops(rows((1, 0, "dart.exe", "dart pub get"), (2, 0, "dart.exe", "dart test x"),
                                   (3, 0, "dart.exe", "dart compile exe y"), (4, 0, "flutter_tester.exe", "t")),
                              DEFAULTS)
    assert [line for _, line in found] == ["dart test x", "dart compile exe y", "t"]


def test_names_and_words_are_configurable():
    found = _slots.heavy_tops(rows((1, 0, "ninja", "ninja all"), (2, 0, "cargo", "cargo b"), (3, 0, "make", "make x")),
                              ["ninja", "make install"])
    assert [name for name, _ in found] == ["ninja"]


def test_ps_rows_parse():
    text = "  10     1 cargo           cargo test --workspace\n 11 10 /usr/bin/rustc rustc --edition 2021\nbad\n"
    assert _slots.parse_ps(text) == [("10", "1", "cargo", "cargo test --workspace"),
                                     ("11", "10", "rustc", "rustc --edition 2021")]


# --- a process that does no work ---------------------------------------------------------------------------------


@pytest.fixture
def idle_process():
    """(process name, a mark in its command line): one that only sleeps, started for the test."""
    if os.name == "nt":
        mark, argv = "127.0.0.77", [shutil.which("ping"), "-n", "120", "127.0.0.77"]
        name = "ping"
    else:
        mark = "61.7341"
        argv, name = [shutil.which("sleep"), mark], "sleep"
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    yield name, mark
    process.kill()
    process.wait()


@pytest.mark.skipif(sys.platform == "darwin", reason="no CPU time to sample through ps")
def test_an_old_process_that_uses_no_cpu_is_not_counted(slot_dir, idle_process, monkeypatch):
    name, mark = idle_process
    time.sleep(0.5)  # past its start-up
    config = _slots.SlotConfig(dir=slot_dir, processes=[name])
    assert [line for line in _slots.Slot(config).lister() if mark in line]  # young: it counts
    monkeypatch.setattr(_slots, "IDLE_AFTER", 0.0, raising=False)
    monkeypatch.setattr(_slots, "IDLE_SAMPLE", 1.0, raising=False)
    assert not [line for line in _slots.Slot(config).lister() if mark in line]


def proc(pid, ppid, name, cpu, age=3600.0, started=None, line=None, cwd=None):
    return _procs.Proc(pid, ppid, name, line or name, age, cpu, pid if started is None else started, cwd)


def watch(*tables, processes=("cargo", "flutter_tester"), sample=5.0):
    """`Builds` over `tables` ({pid: Proc} at each look at the system, the last repeating), on a clock that only
    its sleeping moves."""
    left, now, slept = list(tables), [0.0], []

    def snapshot():
        table = left.pop(0) if len(left) > 1 else left[0]
        return {"local": {p.pid: p for p in table}}

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    builds = _slots.Builds(_slots.SlotConfig(processes=list(processes)), snapshot=snapshot, sample=sample,
                           clock=lambda: now[0], sleep=sleep)
    return builds, now, slept


def idle_of(builds):
    return {b.pid: b.idle for b in builds.look()}


def test_an_old_build_with_no_cpu_between_two_samples_is_idle():
    builds, _, slept = watch([proc(10, 1, "flutter_tester", 4.0)])
    assert idle_of(builds) == {10: True} and slept == [5.0]


def test_a_young_build_counts_and_nothing_is_waited_for():
    builds, _, slept = watch([proc(10, 1, "cargo", 0.0, age=599.0)])
    assert idle_of(builds) == {10: False} and slept == []


def test_a_build_that_waits_for_a_moment_still_counts():
    """It used CPU between the two samples, however long it paused inside them."""
    builds, _, _ = watch([proc(10, 1, "cargo", 4.0)], [proc(10, 1, "cargo", 4.5)])
    assert idle_of(builds) == {10: False}


def test_the_work_of_a_builds_children_is_its_own():
    before = [proc(10, 1, "cargo", 4.0), proc(11, 10, "test-binary", 100.0)]
    after = [proc(10, 1, "cargo", 4.0), proc(11, 10, "test-binary", 104.0)]
    assert idle_of(watch(before, after)[0]) == {10: False}
    started = [proc(10, 1, "cargo", 4.0), proc(12, 10, "cc", 0.0)]
    assert idle_of(watch([proc(10, 1, "cargo", 4.0)], started)[0]) == {10: False}
    # A process that is older than its "parent" was started by an earlier holder of that pid.
    other = [proc(10, 1, "cargo", 4.0, started=50), proc(11, 10, "busy", 1.0, started=2)]
    later = [proc(10, 1, "cargo", 4.0, started=50), proc(11, 10, "busy", 9.0, started=2)]
    assert idle_of(watch(other, later)[0]) == {10: True}


def test_a_later_look_uses_the_samples_already_taken():
    builds, now, slept = watch([proc(10, 1, "cargo", 4.0)])
    assert idle_of(builds) == {10: True}
    assert idle_of(builds) == {10: True} and slept == [5.0]  # at once after: no second wait
    now[0] += 30.0
    assert idle_of(builds) == {10: True} and slept == [5.0]


def test_a_build_that_wakes_counts_again():
    table = [proc(10, 1, "cargo", 4.0)]
    builds, now, _ = watch(table, table, [proc(10, 1, "cargo", 9.0)])
    assert idle_of(builds) == {10: True}
    now[0] += 10.0
    assert idle_of(builds) == {10: False}


def test_a_process_whose_cpu_time_is_not_known_counts():
    builds, _, slept = watch([proc(10, 1, "cargo", None)])
    assert idle_of(builds) == {10: False} and slept == []


DUMP = """100
1000.50 3000.00
@stat
7 (flutter_tester) S 1 7 7 0 -1 4194560 100 0 0 0 2 1 0 0 20 0 9 0 500 1000 10 1844
8 (car go) x) R 1 8 8 0 -1 4194560 100 0 0 0 300 100 20 10 20 0 9 0 90000 1000 10 1844
@args
      7 /opt/flutter/flutter_tester --disable-vm-service
      8 cargo test --workspace
@cwd
lrwxrwxrwx 1 u u 0 Jan  1 00:00 /proc/7/cwd -> /home/u/a project
"""


def test_a_proc_dump_gives_age_cpu_time_and_folder():
    found = _procs.parse_dump(DUMP)
    tester, cargo = found[7], found[8]
    assert (tester.name, tester.ppid, tester.cpu, tester.age) == ("flutter_tester", 1, 0.03, 995.5)
    assert tester.line == "/opt/flutter/flutter_tester --disable-vm-service" and tester.cwd == "/home/u/a project"
    assert (cargo.name, cargo.cpu, cargo.age, cargo.cwd) == ("car go) x", 4.3, 100.5, None)


def test_an_idle_build_inside_wsl_is_not_counted(monkeypatch):
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0, DUMP, "")

    monkeypatch.setattr(_procs.subprocess, "run", run)
    builds = _slots.Builds(_slots.SlotConfig(), snapshot=lambda: {"wsl Box": _procs.wsl_processes("Box")},
                           sample=0.0, sleep=lambda seconds: None)
    [tester] = builds.look()
    assert (tester.system, tester.name, tester.pid, tester.idle) == ("wsl Box", "flutter_tester", 7, True)
    assert commands[0][:6] == ["wsl", "-d", "Box", "--exec", "sh", "-c"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_the_wsl_script_reads_this_linux(monkeypatch):
    real = subprocess.run
    monkeypatch.setattr(_procs.subprocess, "run", lambda argv, **kw: real(argv[4:], **kw))  # no wsl.exe prefix
    found = _procs.wsl_processes("any")[os.getpid()]
    assert found.cpu > 0 and found.age >= 0 and found.cwd == os.getcwd() and found.line


def test_this_process_is_listed_with_its_folder_and_times():
    me = _procs.local_processes(lambda name: True)[os.getpid()]
    assert me.line and me.age is not None and me.age >= 0
    if os.name == "nt" or sys.platform.startswith("linux"):
        assert me.cpu > 0 and Path(me.cwd) == Path.cwd()


# --- --status --------------------------------------------------------------------------------------------------


def everything_under(folder):
    return sorted((str(p), p.stat().st_mtime_ns) for p in folder.rglob("*"))


def test_status_says_what_runs_who_waits_and_what_is_short(slot_dir, waiting_process, monkeypatch):
    for name in _slots.SETTINGS:
        monkeypatch.delenv(_slots.SETTINGS[name][0], raising=False)
    second = leave_ticket(slot_dir, 1_700_000_100_000_000_000, waiting_process.pid)
    first = leave_ticket(slot_dir, 1_700_000_200_000_000_000 - _slots.FRONT_OFFSET_NS, os.getpid())
    dead = leave_ticket(slot_dir, 5, 999_999_999, start="1")
    before = everything_under(slot_dir)
    builds, _, _ = watch([proc(10, 1, "cargo", 4.0, age=30.0, line="cargo test", cwd="/work/one"),
                          proc(20, 1, "flutter_tester", 1.0, age=700_000.0)])
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), say=lambda m: None,
                       measure=lambda disk: resources(memory=10.0, load=13.0, disk=12.0))
    found = slot.status(builds, disk=slot_dir, now=1_700_000_300.0)

    assert [(b["pid"], b["name"], b["seconds"], b["folder"], b["idle"]) for b in found["builds"]] == [
        (10, "cargo", 30.0, "/work/one", False), (20, "flutter_tester", 700_000.0, None, True)]
    assert found["ceiling"] == 8
    # A caller marked to go first is listed first, with the time it really came.
    assert [(w["pid"], w["since"], w["seconds"], w["front"]) for w in found["waiting"]] == [
        (os.getpid(), "2023-11-14T22:16:40Z", 100.0, True),
        (waiting_process.pid, "2023-11-14T22:15:00Z", 200.0, False)]
    assert [s["measure"] for s in found["short"]] == ["memory", "load", "disk"]
    measures = found["measures"]
    assert (measures["memory_gb"], measures["memory_needed_gb"], measures["load"], measures["disk_free_gb"],
            measures["disk_floor_gb"]) == (10.0, 14.0, 13.0, 12.0, 20.0)
    assert dead.exists() and first.exists() and second.exists()
    assert everything_under(slot_dir) == before  # read-only


def test_status_at_the_ceiling_says_so_beside_the_measures(slot_dir, real_floors):
    builds, _, _ = watch([proc(10, 1, "cargo", 4.0, age=30.0)])
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir, limit=1), measure=lambda disk: resources(disk=5.0))
    assert [s["measure"] for s in slot.status(builds, disk=slot_dir)["short"]] == ["count", "disk"]
    assert not slot_dir.exists()


def test_the_status_command_takes_no_slot(slot_dir, capsys):
    started = time.monotonic()
    assert duho.parse(build_slot.BuildSlot, ["--status", "--json"])() == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {"builds", "ceiling", "waiting", "measures", "short"} and data["waiting"] == []
    assert duho.parse(build_slot.BuildSlot, ["--status"])() == 0
    text = capsys.readouterr().out
    assert "heavy builds:" in text and "waiting: nobody" in text and "a new build" in text
    assert not slot_dir.exists()
    assert time.monotonic() - started < 60


def test_the_status_text_names_each_build_and_waiter():
    text = build_slot.describe({
        "ceiling": 8,
        "builds": [{"system": "wsl Box", "name": "flutter_tester", "pid": 7, "seconds": 615_600.0,
                    "folder": "/home/u/p", "command": "flutter_tester x", "idle": True}],
        "waiting": [{"pid": 41, "since": "2023-11-14T22:15:00Z", "seconds": 190.0, "front": False,
                     "folder": None, "command": ""}],
        "measures": {"memory_gb": 30.0, "memory_needed_gb": 14.0, "commit_gb": 12.5, "commit_needed_gb": 10.0,
                     "load": None, "load_limit": 12.0, "cores": 12,
                     "disk": "/x", "disk_free_gb": 100.0, "disk_floor_gb": 20.0},
        "short": []})
    assert "heavy builds: 0 counted, ceiling 8, 1 idle" in text
    assert "wsl Box flutter_tester  pid 7  7d 3h  /home/u/p  idle, not counted" in text
    assert "1. pid 41  since 2023-11-14T22:15:00Z (3m 10s)" in text
    assert "a new build is short of nothing" in text and "CPU load not measured" in text
    assert "commit 12.5 GB left (Windows), 10 GB needed" in text


# --- the limit ---------------------------------------------------------------------------------------------------


def test_limit_is_the_flag_then_the_file_then_the_configuration(slot_dir):
    slot, _ = make_slot(dir=slot_dir, limit=6)
    assert slot.limit(None) == 6
    slot_dir.mkdir(parents=True)
    (slot_dir / "limit").write_text("3\n", encoding="utf-8")
    assert slot.limit(None) == 3
    assert slot.limit(9) == 9
    (slot_dir / "limit").write_text("zero\n", encoding="utf-8")
    assert slot.limit(None) == 6


def test_the_default_limit_is_eight(slot_dir):
    assert make_slot(dir=slot_dir)[0].limit(None) == 8


def test_a_changed_limit_file_reaches_a_waiting_caller(slot_dir):
    slot_dir.mkdir(parents=True)
    (slot_dir / "limit").write_text("1\n", encoding="utf-8")
    slot, _ = make_slot(["one running"], dir=slot_dir)
    threading.Timer(0.4, lambda: (slot_dir / "limit").write_text("2\n", encoding="utf-8")).start()
    started = time.monotonic()
    assert slot.run([sys.executable, "-c", "pass"], every=0.1, settle=0, poll=0.05) == 0
    assert 0.3 < time.monotonic() - started < 20


# --- running ---------------------------------------------------------------------------------------------------


def test_the_command_runs_and_its_exit_code_comes_back(slot_dir):
    slot, messages = make_slot(dir=slot_dir)
    assert slot.run([sys.executable, "-c", "raise SystemExit(7)"], settle=0, poll=0.05) == 7
    assert any(m.startswith("slot free") for m in messages)
    assert not (slot_dir / "gate").exists()


def test_a_missing_command_is_127_and_frees_the_gate(slot_dir):
    slot, messages = make_slot(dir=slot_dir)
    assert slot.run(["no-such-command-xyz"], settle=0) == 127
    assert "not found: no-such-command-xyz" in messages
    assert not (slot_dir / "gate").exists()


def test_a_missing_command_ends_at_once_without_joining_the_queue(slot_dir):
    slot, messages = make_slot(["cargo test"], dir=slot_dir, limit=1)
    assert slot.run(["no-such-command-xyz"], max_wait=0) == 127
    assert messages == ["not found: no-such-command-xyz"]
    assert not (slot_dir / "queue").exists()


def test_no_free_slot_is_exit_1_naming_who_holds_them(slot_dir):
    slot, messages = make_slot(["windows cargo: cargo test", "wsl d cargo: x"], dir=slot_dir, limit=2)
    assert slot.run([sys.executable, "-c", "pass"], max_wait=0, every=0.05) == 1
    assert "no slot after 0 s; running:" in messages
    assert "  windows cargo: cargo test" in messages


def test_without_a_command_it_only_waits(slot_dir):
    slot, _ = make_slot(dir=slot_dir)
    assert slot.run([]) == 0
    assert not (slot_dir / "gate").exists()


def test_the_gate_is_held_until_the_settle_time(slot_dir):
    slot, _ = make_slot(dir=slot_dir)
    seen = []
    slot.run([sys.executable, "-c", "import time; time.sleep(1.5)"], settle=0.5, poll=0.1,
             popen=lambda argv, **kw: (seen.append((slot_dir / "gate").exists()), subprocess.Popen(argv, **kw))[1])
    assert seen == [True]
    assert not (slot_dir / "gate").exists()


def test_the_command_line_runs_it(slot_dir, tmp_path, capsys, monkeypatch):
    slot_dir.mkdir(parents=True)
    (slot_dir / "limit").write_text("1000\n", encoding="utf-8")
    marker = tmp_path / "ran.txt"
    command = duho.parse(build_slot.BuildSlot, ["--settle", "0", "--", sys.executable, "-c",
                                               f"open({str(marker)!r}, 'w').write('x'); print('out-only')"])
    assert command() == 0
    out = capsys.readouterr()
    assert marker.read_text() == "x"
    assert "slot free" in out.err and "slot free" not in out.out


# --- the lock directory, shared with the shell gates ------------------------------------------------------------


def test_the_gate_lock_writes_a_holder_file_and_removes_it_first(tmp_path):
    path = tmp_path / "canoa_gate.lock"
    lock = _slots.GateLock(path, "label")
    lock.acquire()
    text = (path / "holder").read_text(encoding="utf-8").splitlines()[0]
    assert text.startswith(f"label pid {os.getpid()} ") and text.endswith("Z")
    assert lock.holder() == text
    lock.release()
    assert not path.exists()


def test_the_gate_lock_waits_for_a_directory_a_shell_script_made(tmp_path):
    path = tmp_path / "gate.lock"
    path.mkdir()
    (path / "holder").write_text("shell label pid 1 2026-01-01T00:00:00Z\n", encoding="utf-8")
    messages = []
    lock = _slots.GateLock(path, "new", every=0.05, say=messages.append)

    def finish():
        (path / "holder").unlink()
        path.rmdir()

    threading.Timer(0.3, finish).start()
    lock.acquire()
    assert any("held by shell label pid 1" in m for m in messages)
    lock.release()


def test_a_second_process_makes_the_first_wait(tmp_path):
    """Two callers on one lock directory: the second does not enter until the first leaves."""
    path = tmp_path / "gate.lock"
    script = tmp_path / "holder.py"
    script.write_text(
        "import sys, time\nsys.path.insert(0, %r)\nimport _slots\n"
        "lock = _slots.GateLock(__import__('pathlib').Path(sys.argv[1]), 'other')\n"
        "lock.acquire(); print('held', flush=True); time.sleep(1.0); lock.release()\n"
        % str(Path(_slots.__file__).parent), encoding="utf-8")
    other = subprocess.Popen([sys.executable, str(script), str(path)], stdout=subprocess.PIPE, text=True)
    assert other.stdout.readline().strip() == "held"
    started = time.monotonic()
    lock = _slots.GateLock(path, "first", every=0.1, say=lambda m: None)
    lock.acquire()
    assert time.monotonic() - started >= 0.5
    assert "first pid" in lock.holder()
    lock.release()
    other.wait(timeout=30)


def test_the_lock_path_is_configured_or_beside_the_slots(tmp_path, monkeypatch):
    import agent_tools
    local = tmp_path / "local.toml"
    local.write_text('[gate]\nlock = "$LOCALAPPDATA/shared_gate.lock"\n', encoding="utf-8")
    config = agent_tools.load(None, local=local)
    assert _slots.lock_path(config) == Path(os.environ["LOCALAPPDATA"]) / "shared_gate.lock"
    assert _slots.lock_path(agent_tools.load(None, local=tmp_path / "none.toml")).name == "agent_gate.lock"


# --- old and new callers at the same time ----------------------------------------------------------------------


def test_a_gate_held_by_the_old_script_keeps_the_new_command_out(slot_dir, legacy):
    holder = legacy_run(legacy, "hold", "1.5", wait=False)
    try:
        slot, _ = make_slot(dir=slot_dir)
        assert slot.take_gate() is False
        started = time.monotonic()
        assert slot.run([sys.executable, "-c", "pass"], every=0.1, settle=0, poll=0.05) == 0
        assert time.monotonic() - started > 0.5  # it waited for the old script to leave
    finally:
        holder.wait(timeout=30)
    assert not (slot_dir / "gate").exists()


def test_a_gate_held_by_the_new_command_keeps_the_old_script_out(slot_dir, legacy):
    slot, _ = make_slot(dir=slot_dir)
    assert slot.take_gate() is True
    try:
        assert legacy_run(legacy, "try") == "busy"
    finally:
        slot.release_gate()
    assert legacy_run(legacy, "try") == "took"
    assert not (slot_dir / "gate").exists()


def test_a_gate_the_old_script_left_behind_is_taken_over(slot_dir, legacy):
    assert legacy_run(legacy, "leave") == "left"
    assert (slot_dir / "gate" / "pid").exists()
    slot, _ = make_slot(dir=slot_dir)
    assert slot.take_gate() is True
    assert int((slot_dir / "gate" / "pid").read_text()) == os.getpid()
    slot.release_gate()


def test_a_gate_the_new_command_left_behind_is_taken_over_by_the_old_script(slot_dir, legacy, tmp_path):
    script = tmp_path / "leave_new.py"
    script.write_text(
        "import sys, pathlib\nsys.path.insert(0, %r)\nimport _slots\n"
        "s = _slots.Slot(_slots.SlotConfig(), lister=lambda: [])\nassert s.take_gate()\n"
        % str(Path(_slots.__file__).parent), encoding="utf-8")
    subprocess.run([sys.executable, str(script)], check=True)
    assert (slot_dir / "gate" / "pid").exists()
    assert legacy_run(legacy, "try") == "took"


def test_the_old_script_and_the_new_command_run_at_once_on_one_slot_directory(slot_dir, legacy):
    """BUILD_SLOT_LEGACY, when set, names the earlier build_slot.py: it then runs for real, beside the new
    command, on the test's own slot directory and with a limit no machine reaches. Otherwise the stand-in holds
    the gate the way that script does."""
    slot_dir.mkdir(parents=True)
    (slot_dir / "limit").write_text("1000\n", encoding="utf-8")
    old =os.environ.get("BUILD_SLOT_LEGACY")
    if old and Path(old).is_file():
        first = subprocess.Popen([sys.executable, "-I", old, "--max-wait", "60", "--every", "1", "--settle", "1", "--",
                                  sys.executable, "-c", "import time; time.sleep(3)"], env=dict(os.environ))
    else:
        first = legacy_run(legacy, "hold", "1.5", wait=False)
    time.sleep(0.5)
    slot = _slots.Slot(_slots.SlotConfig(), say=lambda m: None)
    assert slot.run([sys.executable, "-c", "pass"], every=0.2, settle=0, poll=0.1) == 0
    assert first.wait(timeout=60) == 0
    assert not (slot_dir / "gate").exists()


# --- a lock whose holder is gone -------------------------------------------------------------------------------


def leave_lock(tmp_path, path):
    """A process takes the gate lock and dies holding it."""
    script = tmp_path / "leave_lock.py"
    script.write_text(
        "import os, pathlib, sys\nsys.path.insert(0, %r)\nimport _slots\n"
        "_slots.GateLock(pathlib.Path(sys.argv[1]), 'gone').acquire()\nos._exit(0)\n"
        % str(Path(_slots.__file__).parent), encoding="utf-8")
    subprocess.run([sys.executable, str(script), str(path)], check=True)
    assert (path / "holder").is_file()


def test_the_gate_lock_of_a_dead_process_is_taken_over_and_said(tmp_path):
    path = tmp_path / "gate.lock"
    leave_lock(tmp_path, path)
    messages = []
    lock = _slots.GateLock(path, "next", every=0.05, say=messages.append)
    lock.acquire(max_wait=20)
    assert lock.holder().startswith(f"next pid {os.getpid()} ")
    assert any("taking it over" in m and "gone pid" in m for m in messages)
    assert not Path(str(path) + ".takeover").exists()
    lock.release()
    assert not path.exists()


def test_a_reused_pid_does_not_keep_the_lock(tmp_path):
    """The holder's pid now belongs to a process that started at another time (this one stands in for it)."""
    if not (os.name == "nt" or sys.platform.startswith("linux")):
        pytest.skip("this platform does not give a process's start time")
    path = tmp_path / "gate.lock"
    lock = _slots.GateLock(path, "old")
    lock.acquire()
    lines = (path / "holder").read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].split("start=")[0] + "start=1"
    (path / "holder").write_text("\n".join(lines) + "\n", encoding="utf-8")
    other = _slots.GateLock(path, "new", every=0.05, say=lambda m: None)
    other.acquire(max_wait=20)
    assert other.holder().startswith("new pid")
    other.release()


def test_a_live_holder_keeps_the_lock(tmp_path):
    path = tmp_path / "gate.lock"
    first = _slots.GateLock(path, "first")
    first.acquire()
    with pytest.raises(TimeoutError, match="first pid"):
        _slots.GateLock(path, "second", every=0.05, say=lambda m: None).acquire(max_wait=0.3)
    first.release()


def test_a_dead_pid_a_shell_wrote_is_judged_by_the_platform(tmp_path):
    """Git Bash on Windows writes an MSYS pid, which names no Windows process while its shell still runs."""
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    path = tmp_path / "gate.lock"
    path.mkdir()
    (path / "holder").write_text(f"shell pid {gone.pid} 2026-01-01T00:00:00Z\n", encoding="utf-8")
    messages = []
    lock = _slots.GateLock(path, "new", every=0.05, say=messages.append)
    if os.name == "nt":
        with pytest.raises(TimeoutError):
            lock.acquire(max_wait=0.3)
        assert any("ps -ef" in m for m in messages)
    else:
        lock.acquire(max_wait=20)
        lock.release()


@pytest.mark.skipif(os.name != "nt", reason="Windows process access")
def test_a_process_that_may_not_be_opened_is_alive(monkeypatch):
    kernel = types.SimpleNamespace(OpenProcess=lambda *args: 0)
    monkeypatch.setattr(_slots, "_kernel32", lambda: kernel)
    monkeypatch.setattr(_slots.ctypes, "get_last_error", lambda: 5)
    assert _slots.alive(1234) is True
    monkeypatch.setattr(_slots.ctypes, "get_last_error", lambda: 87)
    assert _slots.alive(1234) is False


# --- admission by load and resources -----------------------------------------------------------------------------


def resources(memory=64.0, load=1.0, cores=12, disk=500.0, commit=None, grows=False):
    return _slots.Resources(memory_gb=memory, load=load, cores=cores, disk_free_gb=disk, commit_gb=commit,
                            commit_grows=grows)


@pytest.fixture
def real_floors(monkeypatch):
    for name in _slots.SETTINGS:
        monkeypatch.delenv(_slots.SETTINGS[name][0], raising=False)


def gated_slot(slot_dir, readings, builds=(), **kw):
    """A slot whose measures come from `readings`, the last one repeating."""
    messages = []
    left = list(readings)
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir, **kw), lister=lambda: list(builds), say=messages.append,
                       measure=lambda disk: left.pop(0) if len(left) > 1 else left[0])
    return slot, messages


@pytest.mark.parametrize("short, word", [
    ({"memory": 11.5}, "memory short by 2.5 GB"),
    ({"load": 12.5, "cores": 12}, "CPU load 12.5"),
    ({"disk": 12.0}, "8.0 GB short of the 20 GB floor"),
])
def test_a_short_measure_keeps_a_build_out_and_says_which(slot_dir, real_floors, short, word):
    slot, messages = gated_slot(slot_dir, [resources(**short)], builds=["cargo"])
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0)
    assert any(word in line for line in caught.value.reasons), caught.value.reasons
    assert not (slot_dir / "gate").exists()


def test_the_wait_is_explained_once_and_ends_when_the_measure_recovers(slot_dir, real_floors):
    slot, messages = gated_slot(slot_dir, [resources(memory=10.0), resources(memory=10.5), resources(memory=13.0),
                                           resources(memory=14.0)], builds=["cargo"])
    slot.acquire(max_wait=30, every=0.01)
    waiting = [m for m in messages if m.startswith("waiting:")]
    assert len(waiting) == 1 and "memory short by 4.0 GB" in waiting[0]
    assert messages[-1].startswith("slot free")
    slot.release_gate()


def test_the_reserve_and_floor_come_from_the_folder_and_the_environment(slot_dir, real_floors, monkeypatch):
    slot, _ = gated_slot(slot_dir, [resources(memory=10.0)], builds=["cargo"])
    slot_dir.mkdir(parents=True)
    (slot_dir / "per_build_gb").write_text("2\n", encoding="utf-8")
    (slot_dir / "floor_gb").write_text("9\n", encoding="utf-8")
    with pytest.raises(_slots.SlotTimeout):
        slot.acquire(max_wait=0)
    monkeypatch.setenv("BUILD_SLOT_FLOOR_GB", "7")
    assert slot.acquire(max_wait=0, command=False) == ["cargo"]


def test_the_limit_is_still_a_ceiling_and_an_unknown_measure_does_not_block(slot_dir, real_floors):
    slot, _ = gated_slot(slot_dir, [resources()], builds=["a", "b"], limit=2)
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0)
    assert "ceiling 2" in caught.value.reasons[0]
    unknown = _slots.Resources(memory_gb=None, load=None, cores=4, disk_free_gb=None)
    slot, _ = gated_slot(slot_dir, [unknown])
    assert slot.acquire(max_wait=0, command=False) == []


def test_the_disk_measured_is_the_one_the_build_writes_to(slot_dir, tmp_path, real_floors, monkeypatch):
    seen = []
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lambda: [], say=lambda m: None,
                       measure=lambda disk: (seen.append(disk), resources())[1])
    monkeypatch.delenv("CARGO_TARGET_DIR", raising=False)
    slot.acquire(max_wait=0, command=False)
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path / "target"))
    slot.acquire(max_wait=0, command=False)
    slot.acquire(max_wait=0, command=False, disk=tmp_path / "step")
    assert seen == [Path.cwd(), tmp_path / "target", tmp_path / "step"]


def test_this_machine_can_be_measured(tmp_path):
    made = _slots.measure(tmp_path / "not" / "there" / "yet")
    assert made.cores >= 1 and made.disk_free_gb > 0
    assert made.memory_gb is None or made.memory_gb > 0
    assert made.load is None or made.load >= 0
    if os.name == "nt" or sys.platform.startswith("linux"):
        assert made.memory_gb and made.load is not None


def test_with_no_other_heavy_build_memory_and_load_hold_nothing_back(slot_dir, real_floors):
    starved = resources(memory=1.0, load=24.0, cores=12)
    slot, _ = gated_slot(slot_dir, [starved])
    assert slot.acquire(max_wait=0, command=False) == []
    slot, _ = gated_slot(slot_dir, [starved], builds=["cargo"])
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0, command=False)
    assert {"memory", "CPU"} <= {word for line in caught.value.reasons for word in ("memory", "CPU") if word in line}


def test_the_disk_floor_holds_even_with_no_other_build(slot_dir, real_floors):
    slot, _ = gated_slot(slot_dir, [resources(disk=5.0)])
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0, command=False)
    assert "15.0 GB short of the 20 GB floor" in caught.value.reasons[0]


@pytest.mark.skipif(os.name != "nt", reason="GlobalMemoryStatusEx")
def test_windows_memory_and_the_commit_left_are_two_measures(monkeypatch):
    def fake(pointer):
        status = pointer._obj
        status.available, status.avail_page = 20 * _slots.GIB, 3 * _slots.GIB
        return 1
    monkeypatch.setattr(_slots.ctypes.windll.kernel32, "GlobalMemoryStatusEx", fake)
    assert _slots._memory_gb() == (20.0, 3.0)


@pytest.mark.parametrize("memory, commit, grows, short", [
    (16.7, 12.8, True, []),
    (16.7, 12.8, False, ["commit"]),
    (16.7, 9.5, True, ["commit"]),
    (12.0, 30.0, True, ["memory"]),
    (12.0, 9.5, True, ["memory", "commit"]),
    (16.7, None, False, []),
])
def test_the_commit_left_has_a_floor_of_its_own(slot_dir, real_floors, memory, commit, grows, short):
    slot, _ = gated_slot(slot_dir, [resources(memory=memory, commit=commit, grows=grows)], builds=["cargo"])
    assert [kind for kind, _ in slot.shortages(["cargo"], None, slot_dir)] == short
    assert slot.shortages([], None, slot_dir) == []  # with no other build neither holds


def test_the_commit_floor_can_be_set_and_never_passes_a_lowered_memory_floor(slot_dir, real_floors, monkeypatch):
    slot, _ = gated_slot(slot_dir, [resources(commit=12.8, grows=True)], builds=["cargo"])
    monkeypatch.setenv("BUILD_SLOT_COMMIT_FLOOR_GB", "7")
    (_, text), = slot.shortages(["cargo"], None, slot_dir)
    assert "commit left short by 0.2 GB (12.8 GB left, 13 GB needed" in text
    monkeypatch.delenv("BUILD_SLOT_COMMIT_FLOOR_GB")
    monkeypatch.setenv("BUILD_SLOT_FLOOR_GB", "1")
    slot, _ = gated_slot(slot_dir, [resources(commit=7.5, grows=True)], builds=["cargo"])
    assert slot.shortages(["cargo"], None, slot_dir) == []


@pytest.mark.skipif(os.name != "nt", reason="the registry")
@pytest.mark.parametrize("files, grows", [
    (["?:\\pagefile.sys"], True),
    (["C:\\pagefile.sys 0 0"], True),
    (["C:\\pagefile.sys 4096 8192"], False),
    (["C:\\pagefile.sys 4096 8192", "D:\\pagefile.sys 0 0"], True),
    ([], False),
])
def test_whether_windows_sizes_the_page_file(monkeypatch, files, grows):
    import winreg
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (files, winreg.REG_MULTI_SZ))
    assert _slots._page_file_grows() is grows


def test_a_busy_cpu_delays_a_start_only_so_long(slot_dir, real_floors, monkeypatch):
    busy = resources(load=24.0, cores=12)
    slot, messages = gated_slot(slot_dir, [busy], builds=["cargo"])
    with pytest.raises(_slots.SlotTimeout):
        slot.acquire(max_wait=0, command=False)
    monkeypatch.setenv("BUILD_SLOT_MAX_LOAD_WAIT_S", "0.05")
    assert slot.acquire(max_wait=30, every=0.01, command=False) == ["cargo"]
    assert any("CPU load" in m for m in messages if m.startswith("waiting:"))


def test_memory_still_holds_after_the_cpu_patience_runs_out(slot_dir, real_floors, monkeypatch):
    monkeypatch.setenv("BUILD_SLOT_MAX_LOAD_WAIT_S", "0")
    slot, _ = gated_slot(slot_dir, [resources(memory=2.0, load=24.0, cores=12)], builds=["cargo"])
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0, command=False)
    assert [r for r in caught.value.reasons if "memory" in r] and not [r for r in caught.value.reasons if "CPU" in r]


# --- first come, first served -----------------------------------------------------------------------------------


def tickets(slot_dir):
    return sorted(path.name for path in (slot_dir / "queue").glob("*"))


def leave_ticket(slot_dir, arrived, pid, start=None):
    """The ticket of a caller that came before any of this test's."""
    queue = slot_dir / "queue"
    queue.mkdir(parents=True, exist_ok=True)
    path = queue / f"{arrived:020d}-{pid}"
    path.write_text(f"{pid} {start or _slots.process_start(pid) or '?'}\n", encoding="utf-8")
    return path


@pytest.fixture
def waiting_process():
    """A live process to own another caller's ticket."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield process
    process.kill()
    process.wait()


def test_waiters_are_admitted_in_the_order_they_came(slot_dir):
    room = threading.Event()
    admitted = []
    waiting = {"first": threading.Event(), "second": threading.Event()}

    def wait_for_room(name, every):
        def say(message):
            if message.startswith("slot free"):
                admitted.append(name)
            else:
                waiting[name].set()

        slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), say=say, measure=lambda disk: resources(),
                           lister=lambda: [] if room.is_set() else ["cargo"])
        slot.acquire(limit=1, command=False, max_wait=30, every=every)

    # The second looks far more often, so it would get in first if arrival did not count.
    threads = [threading.Thread(target=wait_for_room, args=args, daemon=True)
               for args in (("first", 0.5), ("second", 0.01))]
    for thread, name in zip(threads, waiting):
        thread.start()
        assert waiting[name].wait(10)
    room.set()
    for thread in threads:
        thread.join(30)
    assert admitted == ["first", "second"]
    assert tickets(slot_dir) == []


def test_the_number_ahead_is_said_once_and_again_when_it_changes(slot_dir, waiting_process):
    ahead = [leave_ticket(slot_dir, arrived, waiting_process.pid) for arrived in (1, 2)]
    messages, looks = [], []

    def lister():
        looks.append(len(messages))
        return []

    def say(message):
        messages.append(message)

    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lister, say=say, measure=lambda disk: resources())
    for delay, path in zip((0.3, 0.6), ahead):
        threading.Timer(delay, path.unlink).start()
    slot.acquire(max_wait=30, every=0.01, command=False)
    assert messages == ["waiting: 2 callers ahead in the queue", "waiting: 1 caller ahead in the queue",
                        "slot free: 0 heavy build(s) running"]
    assert looks == [2]  # nothing is measured until the caller is first


def test_a_caller_behind_a_live_one_times_out_and_leaves_no_ticket(slot_dir, waiting_process):
    other = leave_ticket(slot_dir, 1, waiting_process.pid)
    slot, _ = make_slot(["cargo test"], dir=slot_dir)
    with pytest.raises(_slots.SlotTimeout) as caught:
        slot.acquire(max_wait=0)
    assert caught.value.reasons == ["1 caller ahead in the queue"]
    assert caught.value.builds == ["cargo test"]
    assert tickets(slot_dir) == [other.name]
    assert not (slot_dir / "gate").exists()


def test_a_dead_callers_ticket_is_skipped_and_removed(slot_dir):
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    leave_ticket(slot_dir, 1, gone.pid, start="1")
    slot, _ = make_slot(dir=slot_dir)
    slot.acquire(max_wait=0, command=False)
    assert tickets(slot_dir) == []


def test_a_ticket_whose_pid_was_reused_is_dead(slot_dir, waiting_process):
    if _slots.process_start(waiting_process.pid) is None:
        pytest.skip("this platform does not give a process's start time")
    leave_ticket(slot_dir, 1, waiting_process.pid, start="1")
    slot, _ = make_slot(dir=slot_dir)
    slot.acquire(max_wait=0, command=False)
    assert tickets(slot_dir) == []


def test_the_ticket_names_the_caller_and_is_removed_on_timeout(slot_dir, real_floors):
    seen = []

    def measure(disk):
        seen.extend((path.name, path.read_text(encoding="utf-8")) for path in (slot_dir / "queue").glob("*"))
        return resources(disk=5.0)

    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lambda: [], say=lambda m: None, measure=measure)
    with pytest.raises(_slots.SlotTimeout):
        slot.acquire(max_wait=0, command=False)
    [(name, text)] = seen
    assert name.endswith(f"-{os.getpid()}")
    assert text.split() == [str(os.getpid()), _slots.process_start(os.getpid()) or "?"]
    assert tickets(slot_dir) == []


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_the_ticket_is_removed_on_an_exception(slot_dir, error):
    seen = []

    def lister():
        seen.extend(tickets(slot_dir))
        raise error("stop")

    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lister, say=lambda m: None)
    with pytest.raises(error):
        slot.acquire()
    assert len(seen) == 1
    assert tickets(slot_dir) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to delete an open file")
def test_a_ticket_being_read_is_still_removed(slot_dir):
    closed = []

    def lister():
        [path] = (slot_dir / "queue").glob("*")
        reader = path.open(encoding="utf-8")
        threading.Timer(0.3, lambda: (reader.close(), closed.append(True))).start()
        return []

    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lister, say=lambda m: None,
                       measure=lambda disk: resources())
    slot.acquire(command=False)
    assert closed == [True]
    assert tickets(slot_dir) == []


def test_a_caller_marked_front_goes_before_earlier_ordinary_waiters(slot_dir, monkeypatch):
    monkeypatch.delenv(_slots.FRONT_VARIABLE, raising=False)
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lambda: [], say=lambda m: None)
    ordinary = slot.take_ticket()
    slot.front = True
    first = slot.take_ticket()
    later_front = slot.take_ticket()
    try:
        assert slot.ahead_of(first) == 0
        assert slot.ahead_of(later_front) == 1
        assert slot.ahead_of(ordinary) == 2
    finally:
        for ticket in (ordinary, first, later_front):
            ticket.unlink()


def test_the_front_variable_marks_a_child_of_the_gate(slot_dir, monkeypatch):
    slot = _slots.Slot(_slots.SlotConfig(dir=slot_dir), lister=lambda: [], say=lambda m: None)
    ordinary = slot.take_ticket()
    monkeypatch.setenv(_slots.FRONT_VARIABLE, "1")
    child = slot.take_ticket()
    try:
        assert slot.ahead_of(child) == 0 and slot.ahead_of(ordinary) == 1
    finally:
        ordinary.unlink()
        child.unlink()


def test_the_cpu_patience_counts_from_entering_the_queue(slot_dir, real_floors, monkeypatch):
    """A caller that waited its patience behind others is not held by the CPU again at the head."""
    monkeypatch.setenv("BUILD_SLOT_MAX_LOAD_WAIT_S", "0.2")
    slot, _ = gated_slot(slot_dir, [resources(load=24.0, cores=12)], builds=["cargo"])
    blocker = slot.take_ticket()
    released = []

    def release_later():
        time.sleep(0.3)
        blocker.unlink()
        released.append(time.monotonic())

    thread = threading.Thread(target=release_later)
    thread.start()
    assert slot.acquire(max_wait=30, every=0.01, command=False) == ["cargo"]
    admitted = time.monotonic()
    thread.join()
    assert admitted - released[0] < 0.15
