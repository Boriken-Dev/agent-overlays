"""`tools/make_icons.py --check` compares pictures: PNG bytes differ with the platform's zlib."""
from __future__ import annotations

import importlib.util
import sys
import zlib
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "make_icons.py"


def test_check_passes_the_same_picture_packed_differently_and_names_a_changed_one(monkeypatch, tmp_path: Path, capsys) -> None:
    if not SCRIPT.is_file():
        pytest.skip("the repository's tools are not beside an installed overlay")
    spec = importlib.util.spec_from_file_location("make_icons_under_test", SCRIPT)
    icons = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(icons)
    monkeypatch.setattr(icons, "ICONS", {"release": icons.ICONS["release"]})
    monkeypatch.setattr(icons, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["make_icons.py", "--check"])
    raw = icons.render(*icons.ICONS["release"])
    target = tmp_path / "overlays" / "release" / "icon.png"
    target.parent.mkdir(parents=True)

    pack = zlib.compress
    with monkeypatch.context() as packing:
        packing.setattr(zlib, "compress", lambda data, level: pack(data, 1))
        other = icons.png(raw)
    assert other != icons.png(raw)
    target.write_bytes(other)
    assert icons.main() == 0, capsys.readouterr().err

    changed = bytearray(raw)
    changed[len(raw) // 2 + 1] ^= 1
    damaged = bytearray(other)
    damaged[-1] ^= 1  # the last chunk's checksum
    for stale in (icons.png(bytes(changed)), icons.png(raw, icons.SIZE, icons.SIZE - 1), other[:-12], bytes(damaged), b"not a png"):
        target.write_bytes(stale)
        assert icons.main() == 1
    assert "icons out of date: release" in capsys.readouterr().err
