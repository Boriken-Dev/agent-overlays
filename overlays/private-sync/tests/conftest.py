"""Make the overlay's lib/python/ importable for the tests, regardless of cwd.

The skill and the hooks load `lib/python/_link.py` by path; the tests import
`_link` directly, so they put `lib/python/` on `sys.path` here.
"""
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "lib" / "python", _ROOT / "tests"):
    s = str(_p)
    if s not in sys.path:
        sys.path.insert(0, s)

import storekit  # noqa: E402


@pytest.fixture(scope="session")
def _store_template(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        for key, value in storekit.GIT_ENV.items():
            patch.setenv(key, value)
        root = tmp_path_factory.mktemp("template") / "store"
        storekit.build(root)
        yield root


@pytest.fixture
def kit(_store_template, tmp_path, monkeypatch):
    """A :class:`storekit.Store` of its own for one test."""
    for key, value in storekit.GIT_ENV.items():
        monkeypatch.setenv(key, value)
    for key in storekit.UNSET:
        monkeypatch.delenv(key, raising=False)
    return storekit.copy(_store_template, tmp_path / "s")
