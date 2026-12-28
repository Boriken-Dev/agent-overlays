"""The tests of this folder run the same inside an agent session as outside one."""
import os
import subprocess
import sys
from pathlib import Path

import tools_env  # noqa: F401  (clears the session variables)

TESTS = Path(__file__).resolve().parent

SESSION = ("ENGINEERING_OVERLAY_ROOT", "AOS_OVERLAY_ROOT", "RELEASE_OVERLAY_ROOT", "PRIVATE_SYNC_OVERLAY_ROOT",
           "AGENTS_HOME", "AGENTS_PROJECT_ROOT", "AGENTS_SCOPE_ROOT", "AGENTS_SCOPE_PIN", "AGENTS_AUDIT_PATTERNS",
           "AGENT_TOOLS_LOCAL", "BUILD_SLOT_FRONT", "BUILD_SLOT_PER_BUILD_GB", "CARGO_TARGET_DIR", "CLAUDECODE",
           "CODEX_HOME")


def test_importing_the_helper_drops_the_variables_of_the_session(tmp_path):
    installed, other = tmp_path / "installed", tmp_path / "other"
    (installed / "lib" / "python").mkdir(parents=True)
    (installed / "overlay.cfg").write_text("", encoding="utf-8")
    other.mkdir()
    env = dict(os.environ, **{name: str(installed) for name in SESSION})
    env["BUILD_SLOT_LEGACY"] = "kept"
    env["PYTHONPATH"] = os.pathsep.join([str(installed / "lib" / "python"), str(other)])
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import os, sys\nsys.path.insert(0, sys.argv[1])\nimport tools_env\n"
        "print(sorted(n for n in sys.argv[2:] if n in os.environ))\nprint(os.environ['BUILD_SLOT_LEGACY'])\n"
        "print(os.environ['PYTHONPATH'])\nprint(any('installed' in entry for entry in sys.path))\n",
        encoding="utf-8", newline="")
    done = subprocess.run([sys.executable, str(probe), str(TESTS), *SESSION], env=env, capture_output=True,
                          encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["[]", "kept", str(other), "False"]


def test_every_test_module_imports_the_helper():
    """One file run by itself is cleared only when it imports the helper."""
    missing = [path.name for path in sorted(TESTS.glob("test_*.py"))
               if not any(line.startswith(("import tools_env", "from tools_env import"))
                          for line in path.read_text(encoding="utf-8").splitlines())]
    assert missing == []
