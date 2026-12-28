"""The environment of this folder's tests: every test module imports it. Importing it drops the variables of the
session, so no test loads an installed overlay or follows an agent session's settings, and puts the checkout's
lib/python/ on sys.path. `no_machine_agent_files` also keeps a test off the real machine files.
(Not a conftest.py: the release overlay's tests import their own.)"""
import os
import sys
from pathlib import Path

import pytest

_SESSION = ("AGENT_TOOLS_LOCAL", "CARGO_TARGET_DIR", "CLAUDECODE", "CODEX_HOME")
_KEPT = ("BUILD_SLOT_LEGACY",)  # names an earlier build_slot.py for the one test that runs it


def _drop_session_variables():
    # Before any test module loads the tools: they read some of these when imported.
    for name in list(os.environ):
        session = name in _SESSION or name.endswith("_OVERLAY_ROOT") or name.startswith(("AGENTS_", "BUILD_SLOT_"))
        if session and name not in _KEPT:
            del os.environ[name]
    # An installed overlay's lib/python/ on PYTHONPATH would answer an import meant for the checkout.
    entries = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    libs = [entry for entry in entries if Path(entry).parts[-2:] == ("lib", "python")
            and (Path(entry).parents[1] / "overlay.cfg").is_file()]
    if libs:
        os.environ["PYTHONPATH"] = os.pathsep.join(entry for entry in entries if entry not in libs)
        dropped = {os.path.normcase(os.path.abspath(entry)) for entry in libs}
        sys.path[:] = [entry for entry in sys.path if os.path.normcase(os.path.abspath(entry)) not in dropped]


_drop_session_variables()

_LIB = Path(__file__).resolve().parents[1] / "lib" / "python"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))


@pytest.fixture(autouse=True)
def no_machine_agent_files(monkeypatch, tmp_path):
    """A test never reads the machine's own agent-tools file or build-slot state."""
    monkeypatch.setenv("AGENT_TOOLS_LOCAL", str(tmp_path / "no-such-local.toml"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    # Whatever this machine is doing, a slot is free unless a test says what is short.
    for name, value in (("PER_BUILD_GB", "0"), ("FLOOR_GB", "0"), ("DISK_FLOOR_GB", "0"), ("MAX_LOAD", "1000000")):
        monkeypatch.setenv("BUILD_SLOT_" + name, value)
