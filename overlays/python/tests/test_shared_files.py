"""The shared files that hold rules of their own: the floors written for pip, and the network guard."""
import importlib.util
import socket
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1] / "repo"


def _load(rel):
    path = REPO / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_floors_keep_the_marker_each_holds_under():
    floors = _load("tools/floor_constraints.py")
    assert floors.pins(
        [
            "numpy>=1.21; python_version < '3.11'",
            "numpy>=1.23 ; python_version >= '3.11'",
            "requests[socks]>=2.31,<3",
            "requests>=2.31",
            "tomli~=2.0",
            "anyio",
            "idna; python_version >= '3.9'",
        ]
    ) == [
        "numpy==1.21 ; python_version < '3.11'",
        "numpy==1.23 ; python_version >= '3.11'",
        "requests==2.31",
        "tomli==2.0",
    ]


@pytest.mark.parametrize("arguments", [(("example.invalid", 80), {}), ((), {"host": "example.invalid", "port": 80})])
def test_a_lookup_of_another_host_is_refused_however_it_is_written(monkeypatch, arguments):
    hermetic = _load("tests/hermetic.py")
    asked = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: asked.append((args, kwargs)))
    blocked = []
    hermetic.install_network_guard(monkeypatch, blocked)
    args, kwargs = arguments
    with pytest.raises(hermetic.NetworkAccessBlocked):
        socket.getaddrinfo(*args, **kwargs)
    assert not asked and len(blocked) == 1
    socket.getaddrinfo(host="localhost", port=80)
    assert len(asked) == 1
