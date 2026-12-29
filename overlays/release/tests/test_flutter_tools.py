"""The Flutter mirror tools: each starts and describes itself without network or credentials, the mirror finds the engineering
overlay's scanner and needs a git identity only when it commits, and the dispatch workflow is the one the mirror carries."""
from __future__ import annotations

import importlib.util
import argparse
import hashlib
import os
import py_compile
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import commit_all, git, init_repo

FLUTTER = Path(__file__).resolve().parents[1] / "flutter"
ENGINEERING = Path(__file__).resolve().parents[2] / "engineering"
ENV = dict(os.environ, ENGINEERING_OVERLAY_ROOT=str(ENGINEERING), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)


def run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", *args], capture_output=True, text=True, env=env or ENV)


@pytest.mark.parametrize("name", ["flutter_sdk", "flutter_mirror", "flutter_artifacts", "flutter_logproxy", "flutter_web_sdk"])
def test_each_tool_compiles(name: str, tmp_path: Path) -> None:
    py_compile.compile(str(FLUTTER / f"{name}.py"), cfile=str(tmp_path / "x.pyc"), doraise=True)


@pytest.mark.parametrize("name", ["flutter_sdk", "flutter_mirror", "flutter_artifacts", "flutter_web_sdk"])
def test_help_runs_with_no_machine_state(name: str, tmp_path: Path) -> None:
    env = dict(ENV, HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    done = run(str(FLUTTER / f"{name}.py"), "--help", env=env)
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout


def test_no_tool_names_a_private_path_or_a_person() -> None:
    for file in FLUTTER.iterdir():
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8")
        assert "~/.agents" not in text, file.name
        assert "devel/" not in text and "C:\\Users" not in text, file.name


def load_mirror():
    os.environ["ENGINEERING_OVERLAY_ROOT"] = str(ENGINEERING)
    spec = importlib.util.spec_from_file_location("flutter_mirror_under_test", FLUTTER / "flutter_mirror.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_web_sdk():
    spec = importlib.util.spec_from_file_location("flutter_web_sdk_under_test", FLUTTER / "flutter_web_sdk.py")
    web = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web)
    return web


def test_web_sdk_manifest_replaces_only_web_zip(tmp_path: Path) -> None:
    web = load_web_sdk()
    base, commit = "1" * 40, "2" * 40
    engine = web.engine_id(base, commit)
    assert len(engine) == 40 and engine != base
    prefix = f"{web.artifacts.PREFIX}/{base}/"
    base_entries = {
        prefix + "flutter-web-sdk.zip": ("a" * 64, 100, "old-web"),
        prefix + "dart-sdk-linux-x64.zip": ("b" * 64, 200, "old-dart"),
        "flutter_infra_release/gradle-wrapper/gradle.zip": ("c" * 64, 300, "gradle"),
    }
    replacement = tmp_path / "web.zip"
    replacement.write_bytes(b"patched web SDK")
    entries, origins, manifest = web.patched_manifest(base, engine, "web-patch", commit, base_entries, replacement)
    assert len(entries) == len(base_entries)
    for path, (sha, size, asset) in entries.items():
        origin = origins[path]
        assert asset == web.artifacts.asset_name(path)
        if origin.endswith("/flutter-web-sdk.zip"):
            assert (sha, size) == (web.artifacts.sha256_file(replacement), replacement.stat().st_size)
        else:
            assert (sha, size) == base_entries[origin][:2]
    assert f"Replaced flutter-web-sdk.zip from web-patch at {commit}" in manifest


def test_web_sdk_publish_uploads_verified_base_and_replacement(monkeypatch, tmp_path: Path) -> None:
    web = load_web_sdk()
    base, commit = "1" * 40, "2" * 40
    prefix = f"{web.artifacts.PREFIX}/{base}/"
    web_zip = tmp_path / "web.zip"
    with zipfile.ZipFile(web_zip, "w") as z:
        for name in ("libraries.json", "kernel/dart2js_platform.dill", "kernel/dart2wasm_platform.dill",
                     "kernel/ddc_outline.dill", "kernel/ddc/stable/dart_sdk.js", "kernel/ddc/canary/dart_sdk.js"):
            z.writestr(name, b"test")
    dart = b"base dart sdk"
    base_entries = {
        prefix + "flutter-web-sdk.zip": ("a" * 64, 100, "old-web"),
        prefix + "dart-sdk-linux-x64.zip": (hashlib.sha256(dart).hexdigest(), len(dart), "old-dart"),
    }
    uploaded = {}
    calls = []

    def gh(*args, **kwargs):
        calls.append(args[:2])
        if args[:2] == ("release", "view"):
            return subprocess.CompletedProcess(args, 1)
        if args[:2] == ("release", "upload"):
            path = Path(args[3])
            uploaded[path.name] = path.read_bytes()
        return subprocess.CompletedProcess(args, 0)

    def download(url, dest):
        assert url.endswith(f"/engine-{base}/old-dart")
        dest.write_bytes(dart)
        return hashlib.sha256(dart).hexdigest(), len(dart)

    monkeypatch.setattr(web.artifacts, "gh", gh)
    monkeypatch.setattr(web.artifacts, "read_manifest", lambda *_: base_entries)
    monkeypatch.setattr(web.artifacts, "download", download)
    args = argparse.Namespace(base_engine=base, source_commit=commit, source_branch="web-patch",
                              target="org/repo", tree=tmp_path / "tree", web_zip=web_zip, dry_run=False)
    web.publish(args)
    engine = web.engine_id(base, commit)
    assert uploaded[f"flutter__{engine}__dart-sdk-linux-x64.zip"] == dart
    assert uploaded[f"flutter__{engine}__flutter-web-sdk.zip"] == web_zip.read_bytes()
    assert b"# Replaced flutter-web-sdk.zip from web-patch" in uploaded["MANIFEST.txt"]
    assert calls[-1] == ("release", "edit")


def test_web_sdk_build_takes_the_sources_with_lf_line_ends(monkeypatch, tmp_path: Path) -> None:
    """A checkout that converts to CRLF on the way out (a Windows default) still builds from LF sources."""
    web = load_web_sdk()
    source = init_repo(tmp_path / "flutter")
    revision = "3" * 40
    files = {"DEPS": f"'dart_revision': '{revision}'\n", "engine/src/flutter/web_sdk/libraries.json": "{\n}\n"}
    for folder in ("lib/web_ui/lib", "third_party/web_test_fonts/lib", "third_party/web_locale_keymap/lib"):
        files[f"engine/src/flutter/{folder}/a.dart"] = "// a\n"
    for name, text in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(text.encode())
    commit_all(source)
    git(source, "config", "core.autocrlf", "true")
    git(source, "config", "core.eol", "crlf")
    (source / "bin/cache/dart-sdk").mkdir(parents=True)
    (source / "bin/cache/dart-sdk/revision").write_bytes(revision.encode())
    base = tmp_path / "base.zip"
    zipfile.ZipFile(base, "w").close()
    real_run = web.run
    monkeypatch.setattr(web, "run", lambda args, cwd=None: real_run(args, cwd) if args[0] == "git" else None)
    monkeypatch.setattr(web, "compile_sdk", lambda *_: None)
    out = tmp_path / "web.zip"
    web.build(argparse.Namespace(source=source, dart_sdk=None, rev="HEAD", base_zip=base, packages=base, out=out,
                                 base_engine="1" * 40, target="org/repo"))
    with zipfile.ZipFile(out) as z:
        assert z.read("libraries.json") == b"{\n}\n"


@pytest.mark.parametrize("platform", ["web", "windows"])
@pytest.mark.parametrize("stamp, refused", [
    ("e" * 40 + "\n", None),
    ("a line of the container's start-up\r\n" + "e" * 40 + "\r\n", None),
    ("f" * 40 + "\n", "holds engine " + "f" * 40),
    (None, "holds engine nothing"),
])
def test_an_image_is_held_to_its_engine_stamp_not_to_the_hash_flutter_works_out(
        monkeypatch, tmp_path: Path, capsys, platform: str, stamp: str | None, refused: str | None) -> None:
    spec = importlib.util.spec_from_file_location("flutter_sdk_under_test", FLUTTER / "flutter_sdk.py")
    sdk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sdk)

    class Served:
        stdout = iter(["FLUTTER_STORAGE_BASE_URL=http://127.0.0.1:1234\n"])

        def terminate(self) -> None:
            pass

    def container_tool(cmd, **kw):
        line, code, out = " ".join(map(str, cmd)), 0, ""
        if "--version --machine" in line:
            out = '{"frameworkVersion": "3.99.0", "engineContentHash": "%s"}' % ("5" * 40)
        elif "engine.stamp" in line:
            code, out = (1, "") if stamp is None else (0, stamp)
        return subprocess.CompletedProcess(cmd, code, out, "")

    class Artifacts:
        raw_version = staticmethod(lambda target, rev, name: "e" * 40)
        read_manifest = staticmethod(lambda target, tag: {"a": "b"})

    monkeypatch.setattr(sdk, "load", lambda name: Artifacts)
    monkeypatch.setattr(sdk, "which_tool", lambda want: "docker")
    monkeypatch.setattr(sdk.subprocess, "Popen", lambda *a, **kw: Served())
    monkeypatch.setattr(sdk.subprocess, "run", container_tool)
    args = argparse.Namespace(emit=None, platform=platform, tool=None, rev="1" * 40, arch="amd64", work=str(tmp_path / "work"),
                              tree=tmp_path, bind="127.0.0.1", storage_host="127.0.0.1", squash=False, smoke=False, push=False)
    if refused:
        with pytest.raises(SystemExit) as stop:
            sdk.cmd_image(args)
        assert refused in str(stop.value) + capsys.readouterr().err
    else:
        assert sdk.cmd_image(args) == 0
        assert "tagged" in capsys.readouterr().out


def test_the_mirror_loads_the_engineering_overlays_scanner() -> None:
    mirror = load_mirror()
    assert mirror.scan.classify(b"PK\x03\x04" + bytes(10), {"a.zip"}) == ("flag", "zip")


def test_the_commit_identity_is_the_machines_and_required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mirror = load_mirror()
    # An empty configuration of the test's own: HOME too (a git that ignores GIT_CONFIG_GLOBAL), no
    # repository around the working folder, and nothing handed down in the environment.
    config = tmp_path / ".gitconfig"
    config.write_text("")
    monkeypatch.chdir(tmp_path)
    for name in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    for name in ("GIT_DIR", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit) as stopped:
        mirror.commit_identity()
    assert "user.name" in str(stopped.value)
    config.write_text("[user]\n\tname = Someone\n\temail = someone@example.test\n")
    assert mirror.commit_identity() == ["-c", "user.name=Someone", "-c", "user.email=someone@example.test"]


def test_the_dispatch_workflow_is_started_by_hand() -> None:
    text = (FLUTTER / "flutter_images_dispatch.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "push:" not in text and "schedule:" not in text
