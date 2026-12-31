"""lib/python/sitecustomize.py: a layered venv's Python refuses ``-`` and writes UTF-8."""
import os
import subprocess
import sys
import venv
from pathlib import Path

import pytest
import tools_env  # noqa: F401  (clears the session variables)

LIB = Path(__file__).resolve().parents[1] / "lib" / "python"


@pytest.fixture(scope="module")
def layered(tmp_path_factory):
    """``(python, site-packages)`` of a venv laid out as dotagents makes one."""
    root = tmp_path_factory.mktemp("venv")
    venv.create(str(root), with_pip=False)
    if os.name == "nt":
        python, packages = root / "Scripts" / "python.exe", root / "Lib" / "site-packages"
    else:
        version = "python%d.%d" % sys.version_info[:2]
        python, packages = root / "bin" / "python", root / "lib" / version / "site-packages"
    (packages / "dotagents-layers.pth").write_text(str(LIB) + "\n", encoding="utf-8")
    return str(python), packages


def run(python, *args, env=None):
    return subprocess.run([python, *args], input="print('ran')\n", capture_output=True, text=True,
                          timeout=60, env=env)


@pytest.mark.parametrize("args", [["-"], ["-I", "-"], ["-I", "-X", "utf8", "-"]])
def test_stdin_refused(layered, args):
    done = run(layered[0], *args)
    assert done.returncode == 2 and done.stdout == "" and "standard input" in done.stderr


def test_other_runs_allowed(layered, tmp_path):
    script = tmp_path / "s.py"
    script.write_text("print('ran')\n", encoding="utf-8")
    for args in (["-I", str(script)], ["-I", "-c", "print('ran')"]):
        assert run(layered[0], *args).stdout == "ran\n"


def test_output_is_utf8(layered, tmp_path):
    script = tmp_path / "s.py"
    script.write_text("import sys\nfor s in (sys.stdout, sys.stderr): print('\\u0179\\u011b\\udc80', file=s)\n",
                      encoding="utf-8")
    done = subprocess.run([layered[0], "-I", str(script)], capture_output=True, timeout=60)
    want = "\u0179\u011b\\udc80"
    assert done.returncode == 0, done.stderr
    assert [out.decode("utf-8").rstrip() for out in (done.stdout, done.stderr)] == [want, want]


def test_pythonioencoding_still_decides(layered, tmp_path):
    script = tmp_path / "s.py"
    script.write_text("import sys\nimport codecs; print(codecs.lookup(sys.stdout.encoding).name)\n", encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="latin-1")
    assert run(layered[0], str(script), env=env).stdout.strip() == "iso8859-1"


def test_outside_a_layered_venv_only_passes_on(tmp_path):
    (tmp_path / "sitecustomize.py").write_text("print('hidden one ran')\n", encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(LIB), str(tmp_path)]))
    base = getattr(sys, "_base_executable", sys.executable)
    done = run(base, "-", env=env)
    assert done.stdout == "hidden one ran\nran\n", done.stderr
