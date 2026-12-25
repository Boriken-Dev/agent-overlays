"""Make the skills importable for the tests, regardless of cwd."""
import sys
from pathlib import Path

for _name in ("pyvenv", "pyshared"):
    _SKILL = Path(__file__).resolve().parents[1] / "skills" / _name
    if str(_SKILL) not in sys.path:
        sys.path.insert(0, str(_SKILL))
