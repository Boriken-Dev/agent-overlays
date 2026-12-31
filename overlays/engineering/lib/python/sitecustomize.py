"""Start-up of a shared agents venv's Python: it refuses a script read from standard input
(``python -``), which with no input loops as a REPL and fills the disk, and it writes UTF-8.

Python imports this module at start-up, under ``-I`` too, where the venv's ``.pth`` puts this folder
on the path. Elsewhere (this folder on ``PYTHONPATH``) it only passes on to the ``sitecustomize`` it
would otherwise hide.
"""
import os
import sys


def _managed_venv():
    """Whether this interpreter's environment is a venv dotagents layered."""
    if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
        return False
    if os.name == "nt":
        packages = os.path.join(sys.prefix, "Lib", "site-packages")
    else:
        version = "python%d.%d" % sys.version_info[:2]
        packages = os.path.join(sys.prefix, "lib", version, "site-packages")
    return os.path.isfile(os.path.join(packages, "dotagents-layers.pth"))


def _refuse_stdin():
    if getattr(sys, "argv", [""])[:1] == ["-"] and _managed_venv():
        sys.stderr.write("Refused: Python reading its script from standard input ('-') can loop as a REPL and "
                         "fill the disk. Write the script to a file and run it.\n")
        sys.stderr.flush()
        os._exit(2)  # SystemExit during start-up is reported as a broken interpreter


def _write_utf8():
    """UTF-8 on stdout and stderr: in a pipe Windows picks the ANSI code page, and a character outside it
    ends the script with UnicodeEncodeError. ``PYTHONIOENCODING`` still decides where it is read."""
    if not _managed_venv() or (os.environ.get("PYTHONIOENCODING") and not sys.flags.ignore_environment):
        return
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # None under pythonw
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def _run_hidden():
    """Import the next ``sitecustomize`` on the path, which this one stands in front of."""
    from importlib.machinery import PathFinder
    from importlib.util import module_from_spec

    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    rest = [p for p in sys.path if p and os.path.normcase(os.path.abspath(p)) != here]
    spec = PathFinder.find_spec("sitecustomize", rest)
    if spec is not None and spec.loader is not None:
        spec.loader.exec_module(module_from_spec(spec))


_refuse_stdin()
_write_utf8()
_run_hidden()
