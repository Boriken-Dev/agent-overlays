"""`build.py oci pull`: an image's files from a registry stand-in on loopback, read the way podman and docker read one."""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest

from conftest import REPO_TOOLS

NAME = "org/flutter"


def digest_of(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


def make_tar(members: list[tuple[str, bytes | str | None, str]], compress: bool = False) -> bytes:
    """Members are (name, content, kind): `file` with bytes, `dir`, `sym` with the target as content."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, content, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            elif kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = content
                tar.addfile(info)
            else:
                info.size = len(content)
                info.mode = 0o755
                tar.addfile(info, io.BytesIO(content))
    return gzip.compress(out.getvalue()) if compress else out.getvalue()


LAYER_ONE = make_tar(
    [
        ("opt/", None, "dir"),
        ("opt/flutter/bin/cache/", None, "dir"),
        ("opt/flutter/bin/cache/engine.stamp", b"abc\n", "file"),
        ("opt/flutter/bin/cache/old.txt", b"old", "file"),
        ("opt/flutter/bin/cache/gone/one.txt", b"1", "file"),
        ("opt/flutter/bin/cache/gone/two.txt", b"2", "file"),
        ("opt/flutter/bin/cache/dart-sdk/bin/dart", b"DART", "file"),
        ("opt/flutter/bin/cache/dart-sdk/bin/dart-link", "dart", "sym"),
        ("opt/flutter/README", b"readme", "file"),
        ("usr/share/other", b"not wanted", "file"),
    ],
    compress=True,
)
# The second layer is plain tar: a whiteout of one file, an opaque directory that then holds a new file, a new file.
LAYER_TWO = make_tar(
    [
        ("opt/flutter/bin/cache/.wh.old.txt", b"", "file"),
        ("opt/flutter/bin/cache/gone/.wh..wh..opq", b"", "file"),
        ("opt/flutter/bin/cache/gone/three.txt", b"3", "file"),
        ("opt/flutter/bin/cache/new.txt", b"new", "file"),
    ]
)


class Registry:
    """A registry on 127.0.0.1: an index of two platforms, a token endpoint and the blobs; `requests` records each path asked."""

    def __init__(self, layers: dict[str, tuple] | None = None, auth: str = "bearer", platforms: list[dict] | None = None) -> None:
        """LAYERS are (bytes, media type[, extra descriptor fields]); a platform of PLATFORMS may carry its own `_layers`."""
        self.blobs: dict[str, bytes] = {}
        self.requests: list[tuple[str, str]] = []
        self.token_requests: list[dict] = []
        self.auth = auth
        layers = layers or {"one": (LAYER_ONE, "application/vnd.oci.image.layer.v1.tar+gzip"), "two": (LAYER_TWO, "application/vnd.oci.image.layer.v1.tar")}
        self.manifests: dict[str, tuple[bytes, str]] = {}
        self.images: dict[str, str] = {}
        platforms = [dict(p) for p in platforms or [{"os": "linux", "architecture": a} for a in ("amd64", "arm64")]]
        listed = []
        for platform in platforms:
            own = platform.pop("_layers", layers)
            config = json.dumps({"os": platform["os"], "architecture": platform["architecture"]}).encode()
            architecture = platform.get("os.version") or platform["architecture"]
            listed.append((architecture, platform))
            self.blobs[digest_of(config)] = config
            entries = []
            for body, media, *extra in own.values():
                self.blobs[digest_of(body)] = body
                entries.append({"mediaType": media, "digest": digest_of(body), "size": len(body), **(extra[0] if extra else {})})
            image = json.dumps(
                {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": digest_of(config), "size": len(config)}, "layers": entries}
            ).encode()
            self.manifests[digest_of(image)] = (image, "application/vnd.oci.image.manifest.v1+json")
            self.images[architecture] = digest_of(image)
        index = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "manifests": [
                    {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": self.images[a], "size": 1, "platform": platform}
                    for a, platform in listed
                ],
            }
        ).encode()
        self.index = digest_of(index)
        self.manifests[self.index] = (index, "application/vnd.oci.image.index.v1+json")
        self.manifests["latest"] = self.manifests[self.index]
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, code, body=b"", headers=None):
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.requests.append((self.path, self.headers.get("Authorization", "")))
                if self.path.startswith("/token"):
                    outer.token_requests.append({"path": self.path, "authorization": self.headers.get("Authorization", "")})
                    return self.send(200, json.dumps({"token": "T0KEN"}).encode())
                if outer.auth == "basic":
                    if self.headers.get("Authorization", "").startswith("Basic "):
                        return self.serve()
                    return self.send(401, b"", {"WWW-Authenticate": 'Basic realm="reg"'})
                if self.headers.get("Authorization") != "Bearer T0KEN":
                    realm = f"http://127.0.0.1:{outer.port}/token"
                    return self.send(401, b"", {"WWW-Authenticate": f'Bearer realm="{realm}",service="stand-in",scope="repository:{NAME}:pull"'})
                self.serve()

            def serve(self):
                _, _, rest = self.path.partition(f"/v2/{NAME}/")
                kind, _, ref = rest.partition("/")
                if kind == "manifests" and ref in outer.manifests:
                    body, media = outer.manifests[ref]
                    return self.send(200, body, {"Content-Type": media})
                if kind == "blobs" and ref in outer.blobs:
                    return self.send(200, outer.blobs[ref])
                self.send(404)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def ref(self) -> str:
        return f"127.0.0.1:{self.port}/{NAME}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def registry():
    made: list[Registry] = []

    def make(**kwargs) -> Registry:
        made.append(Registry(**kwargs))
        return made[-1]

    yield make
    for item in made:
        item.close()


@pytest.fixture(autouse=True)
def no_logins(monkeypatch, tmp_path):
    for name in ("REGISTRY_AUTH_FILE", "XDG_RUNTIME_DIR", "DOCKER_CONFIG", "BUILD_OCI_USER", "BUILD_OCI_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


def tree(base: Path) -> dict[str, bytes]:
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


# --- references -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("ghcr.io/org/name:tag", ("ghcr.io", "org/name", "tag", "")),
        ("registry.example:5000/a/b", ("registry.example:5000", "a/b", "latest", "")),
        ("localhost/x:1", ("localhost", "x", "1", "")),
        ("alpine", ("registry-1.docker.io", "library/alpine", "latest", "")),
        ("docker.io/user/img:2", ("registry-1.docker.io", "user/img", "2", "")),
        ("quay.io/o/i@sha256:" + "a" * 64, ("quay.io", "o/i", "", "sha256:" + "a" * 64)),
        ("quay.io/o/i:t@sha256:" + "b" * 64, ("quay.io", "o/i", "t", "sha256:" + "b" * 64)),
    ],
)
def test_references_are_read_as_docker_reads_them(build, text, expected):
    assert tuple(build.parse_oci_reference(text)) == expected


@pytest.mark.parametrize("text", ["", "a//b", "UPPER/case", "x@sha256:12", "r.io/a/../b", "r.io/a:"])
def test_a_bad_reference_is_refused(build, text):
    with pytest.raises(build.Problem):
        build.parse_oci_reference(text)


# --- pulling ----------------------------------------------------------------------------------------------------


def test_the_chosen_path_is_written_from_every_layer_with_whiteouts_applied(build, registry, tmp_path):
    reg = registry()
    out = tmp_path / "out"
    result = build.oci_pull(f"{reg.ref}:latest", out, "linux/amd64", ["opt/flutter/bin/cache"], report=lambda line: None)
    files = tree(out)
    # A link is made where the system allows it and then reads as its target.
    assert files.pop("opt/flutter/bin/cache/dart-sdk/bin/dart-link", b"DART") == b"DART"
    assert files == {
        "opt/flutter/bin/cache/engine.stamp": b"abc\n",
        "opt/flutter/bin/cache/dart-sdk/bin/dart": b"DART",
        "opt/flutter/bin/cache/gone/three.txt": b"3",
        "opt/flutter/bin/cache/new.txt": b"new",
    }
    assert "opt/flutter/bin/cache/old.txt" not in files, "a whiteout removes the file a lower layer wrote"
    assert "opt/flutter/bin/cache/gone/one.txt" not in files and "opt/flutter/bin/cache/gone/two.txt" not in files, "an opaque directory hides the lower layers' files"
    assert not (out / "usr").exists() and not (out / "opt" / "flutter" / "README").exists(), "only the named path is written"
    assert result["layers"] == 2 and result["platform"] == "linux/amd64"


def test_without_a_path_the_whole_image_is_written(build, registry, tmp_path):
    reg = registry()
    out = tmp_path / "out"
    build.oci_pull(f"{reg.ref}:latest", out, "linux/arm64", report=lambda line: None)
    files = tree(out)
    assert files["usr/share/other"] == b"not wanted" and files["opt/flutter/README"] == b"readme"


def test_an_anonymous_token_is_asked_for_by_the_challenge_and_the_platform_picks_the_manifest(build, registry, tmp_path):
    reg = registry()
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "linux/arm64", ["opt/flutter/README"], report=lambda line: None)
    assert len(reg.token_requests) == 1
    asked = reg.token_requests[0]
    assert asked["authorization"] == "" and "service=stand-in" in asked["path"] and f"scope=repository%3A{NAME.replace('/', '%2F')}%3Apull" in asked["path"]
    paths = [p for p, _ in reg.requests]
    assert f"/v2/{NAME}/manifests/{reg.images['arm64']}" in paths and f"/v2/{NAME}/manifests/{reg.images['amd64']}" not in paths
    assert all(auth == "Bearer T0KEN" for p, auth in reg.requests if "/blobs/" in p), "blobs are asked for with the token"


def test_an_image_pulled_by_digest_and_its_manifest_must_be_the_bytes_that_digest_names(build, registry, tmp_path):
    reg = registry()
    build.oci_pull(f"{reg.ref}@{reg.index}", tmp_path / "ok", "linux/amd64", ["opt/flutter/README"], report=lambda line: None)
    assert (tmp_path / "ok" / "opt" / "flutter" / "README").read_bytes() == b"readme"
    other = "sha256:" + "0" * 64
    reg.manifests[other] = reg.manifests[reg.index]
    with pytest.raises(build.Problem, match="refused .* manifest sha256:0{64}"):
        build.oci_pull(f"{reg.ref}@{other}", tmp_path / "bad", "linux/amd64", report=lambda line: None)


def test_a_blob_that_is_not_its_digest_is_refused_and_nothing_is_written(build, registry, tmp_path):
    reg = registry()
    layer = digest_of(LAYER_ONE)
    reg.blobs[layer] = LAYER_ONE[:-1] + b"X"
    out = tmp_path / "out"
    with pytest.raises(build.Problem, match=f"refused blob {layer}"):
        build.oci_pull(f"{reg.ref}:latest", out, "linux/amd64", report=lambda line: None)
    assert not out.exists() or tree(out) == {}


def test_a_zstd_layer_is_refused_in_words(build, registry, tmp_path):
    body = b"\x28\xb5\x2f\xfd" + b"\0" * 20
    reg = registry(layers={"z": (body, "application/vnd.oci.image.layer.v1.tar+zstd")})
    with pytest.raises(build.Problem, match="zstd, which this tool cannot read"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "linux/amd64", report=lambda line: None)


def test_a_member_that_climbs_out_or_a_link_that_leaves_is_refused(build, registry, tmp_path):
    evil = make_tar([("../escape.txt", b"x", "file")])
    reg = registry(layers={"e": (evil, "application/vnd.oci.image.layer.v1.tar")})
    with pytest.raises(build.Problem, match="leaves the destination"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "linux/amd64", report=lambda line: None)
    assert not (tmp_path / "escape.txt").exists()
    link = make_tar([("a/l", "../../outside", "sym")])
    reg2 = registry(layers={"l": (link, "application/vnd.oci.image.layer.v1.tar")})
    with pytest.raises(build.Problem, match="outside the destination"):
        build.oci_pull(f"{reg2.ref}:latest", tmp_path / "out2", "linux/amd64", report=lambda line: None)


def test_a_file_cannot_be_written_through_a_link_that_leads_out(build, registry, tmp_path):
    if os.name == "nt":
        pytest.skip("makes a symbolic link")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = make_tar([("a/l", "../../../" + outside.name, "sym")])
    # The link is refused at its own entry, so a later member through it is never reached.
    reg = registry(layers={"l": (link, "application/vnd.oci.image.layer.v1.tar"), "w": (make_tar([("a/l/pwn", b"x", "file")]), "application/vnd.oci.image.layer.v1.tar")})
    with pytest.raises(build.Problem):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "linux/amd64", report=lambda line: None)
    assert not (outside / "pwn").exists()


def test_a_platform_the_index_lacks_is_named(build, registry, tmp_path):
    reg = registry()
    with pytest.raises(build.Problem, match="no image for windows/amd64; it has linux/amd64, linux/arm64"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "windows/amd64", report=lambda line: None)


def test_a_missing_image_is_an_error_naming_the_address(build, registry, tmp_path):
    reg = registry()
    with pytest.raises(build.Problem, match="HTTP 404"):
        build.oci_pull(f"{reg.ref}:nosuchtag", tmp_path / "out", "linux/amd64", report=lambda line: None)


# --- credentials -------------------------------------------------------------------------------------------------


def test_a_login_in_the_environment_answers_a_basic_challenge_and_is_never_printed(build, registry, tmp_path, monkeypatch, capsys):
    reg = registry(auth="basic")
    monkeypatch.setenv("BUILD_OCI_USER", "robot")
    monkeypatch.setenv("BUILD_OCI_PASSWORD", "s3cret-pw")
    assert build.main(["--root", str(tmp_path), "oci", "pull", f"{reg.ref}:latest", "--out", str(tmp_path / "out"), "--platform", "linux/amd64", "--path", "opt/flutter/README"]) == 0
    seen = [auth for _, auth in reg.requests if auth]
    assert seen and all(auth == "Basic " + base64.b64encode(b"robot:s3cret-pw").decode() for auth in seen)
    shown = capsys.readouterr()
    assert "s3cret-pw" not in shown.out + shown.err and base64.b64encode(b"robot:s3cret-pw").decode() not in shown.out + shown.err


def test_docker_and_podman_auth_files_are_read_and_a_missing_login_is_named(build, registry, tmp_path, monkeypatch):
    reg = registry(auth="basic")
    with pytest.raises(build.Problem, match="asks for a login and none was found"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "none", "linux/amd64", report=lambda line: None)
    encoded = base64.b64encode(b"alice:pw1").decode()
    docker = tmp_path / "home" / ".docker"
    docker.mkdir(parents=True)
    (docker / "config.json").write_text(json.dumps({"auths": {f"http://{reg.ref.split('/')[0]}": {"auth": encoded}}}), encoding="utf-8")
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "docker", "linux/amd64", ["opt/flutter/README"], report=lambda line: None)
    assert any(auth == "Basic " + encoded for _, auth in reg.requests)
    reg.requests.clear()
    podman = tmp_path / "auth.json"
    podman.write_text(json.dumps({"auths": {reg.ref.split("/")[0]: {"auth": base64.b64encode(b"bob:pw2").decode()}}}), encoding="utf-8")
    monkeypatch.setenv("REGISTRY_AUTH_FILE", str(podman))
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "podman", "linux/amd64", ["opt/flutter/README"], report=lambda line: None)
    assert any(auth == "Basic " + base64.b64encode(b"bob:pw2").decode() for _, auth in reg.requests), "REGISTRY_AUTH_FILE comes first"


def test_a_bearer_token_is_asked_for_with_the_login_when_there_is_one(build, registry, tmp_path, monkeypatch):
    reg = registry()
    monkeypatch.setenv("BUILD_OCI_USER", "u")
    monkeypatch.setenv("BUILD_OCI_PASSWORD", "p")
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "linux/amd64", ["opt/flutter/README"], report=lambda line: None)
    assert reg.token_requests[0]["authorization"] == "Basic " + base64.b64encode(b"u:p").decode()


# --- the command, with no container tool and no repository ----------------------------------------------------------


def test_the_command_runs_from_any_folder_with_no_container_tool_on_path(registry, tmp_path):
    reg = registry()
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")}
    env["PATH"] = str(empty)
    env["NO_PROXY"] = "127.0.0.1"
    for name in ("HOME", "USERPROFILE"):
        env[name] = str(tmp_path / "home")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    out = tmp_path / "out"
    script = REPO_TOOLS / "build.py"
    done = subprocess.run(
        [sys.executable, "-I", str(script), "oci", "pull", f"{reg.ref}:latest", "--out", str(out), "--platform", "linux/amd64", "--path", "opt/flutter/bin/cache/engine.stamp"],
        cwd=elsewhere, env=env, capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    assert (out / "opt" / "flutter" / "bin" / "cache" / "engine.stamp").read_bytes() == b"abc\n"
    assert "ok: 1 files from 2 layers" in done.stdout
    assert not (elsewhere / "tools").exists(), "no repository configuration is read or made"


# --- Windows images and layers a registry does not hold -------------------------------------------------------------------

WINDOWS_LAYER = make_tar(
    [
        ("Files/", None, "dir"),
        ("Files/sdks/flutter/bin/cache/engine.stamp", b"win-stamp\n", "file"),
        ("Files/sdks/flutter/bin/cache/dart-sdk/bin/dart.exe", b"DART.EXE", "file"),
        ("Files/sdks/flutter/README", b"readme", "file"),
        ("Files/Windows/System32/other.dll", b"not wanted", "file"),
        ("Hives/Software_Delta", b"registry hive", "file"),
        ("Hives/", None, "dir"),
        ("UtilityVM/Files/x", b"ignored", "file"),
    ],
    compress=True,
)
WINDOWS_LAYER_TWO = make_tar(
    [
        ("Files/sdks/flutter/bin/cache/engine.stamp", b"win-stamp-2\n", "file"),
        ("Files/sdks/flutter/bin/cache/.wh.dart-sdk", b"", "file"),
    ],
    compress=True,
)
GZIP = "application/vnd.docker.image.rootfs.diff.tar.gzip"


def test_a_windows_images_files_are_those_under_files_and_hives_are_not_files(build, registry, tmp_path):
    reg = registry(
        layers={"w": (WINDOWS_LAYER, GZIP)},
        platforms=[{"os": "windows", "architecture": "amd64", "os.version": "10.0.20348.1"}, {"os": "linux", "architecture": "amd64"}],
    )
    out = tmp_path / "out"
    result = build.oci_pull(f"{reg.ref}:latest", out, "windows/amd64", ["sdks/flutter/bin/cache"], report=lambda line: None)
    assert tree(out) == {"sdks/flutter/bin/cache/engine.stamp": b"win-stamp\n", "sdks/flutter/bin/cache/dart-sdk/bin/dart.exe": b"DART.EXE"}
    everything = tmp_path / "all"
    build.oci_pull(f"{reg.ref}:latest", everything, "windows/amd64", report=lambda line: None)
    assert sorted(tree(everything)) == ["Windows/System32/other.dll", "sdks/flutter/README", "sdks/flutter/bin/cache/dart-sdk/bin/dart.exe", "sdks/flutter/bin/cache/engine.stamp"]
    assert not (everything / "Hives").exists() and not (everything / "UtilityVM").exists() and result["layers"] == 1


def test_a_later_windows_layer_replaces_and_whites_out_what_an_earlier_one_wrote(build, registry, tmp_path):
    reg = registry(
        layers={"a": (WINDOWS_LAYER, GZIP), "b": (WINDOWS_LAYER_TWO, GZIP)},
        platforms=[{"os": "windows", "architecture": "amd64", "os.version": "10.0.20348.1"}],
    )
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "windows/amd64", ["sdks/flutter/bin/cache"], report=lambda line: None)
    assert tree(tmp_path / "out") == {"sdks/flutter/bin/cache/engine.stamp": b"win-stamp-2\n"}


def test_the_windows_image_is_chosen_by_os_architecture_and_os_version(build, registry, tmp_path):
    old = {"o": (make_tar([("Files/v.txt", b"old", "file")], compress=True), GZIP)}
    new = {"n": (make_tar([("Files/v.txt", b"new", "file")], compress=True), GZIP)}
    reg = registry(
        platforms=[
            {"os": "windows", "architecture": "amd64", "os.version": "10.0.17763.5000", "_layers": old},
            {"os": "windows", "architecture": "amd64", "os.version": "10.0.20348.2113", "_layers": new},
            {"os": "windows", "architecture": "arm64", "os.version": "10.0.99999.1", "_layers": old},
        ]
    )
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "highest", "windows/amd64", report=lambda line: None)
    assert (tmp_path / "highest" / "v.txt").read_bytes() == b"new", "the highest os.version when none is named"
    build.oci_pull(f"{reg.ref}:latest", tmp_path / "named", "windows/amd64/10.0.17763", report=lambda line: None)
    assert (tmp_path / "named" / "v.txt").read_bytes() == b"old"
    with pytest.raises(build.Problem, match="no image for windows/amd64/10.0.9; it has windows/amd64/10.0.17763.5000"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "none", "windows/amd64/10.0.9", report=lambda line: None)
    with pytest.raises(build.Problem, match="no image for linux/amd64"):
        build.oci_pull(f"{reg.ref}:latest", tmp_path / "linux", "linux/amd64", report=lambda line: None)


@pytest.mark.parametrize(
    "layer",
    [
        (b"x", "application/vnd.docker.image.rootfs.foreign.diff.tar.gzip"),
        (b"y", "application/vnd.oci.image.layer.nondistributable.v1.tar+gzip"),
        (b"z", GZIP, {"urls": ["https://elsewhere.invalid/blob"]}),
    ],
)
def test_a_layer_held_at_another_address_is_skipped_with_a_note_and_never_asked_for(build, registry, tmp_path, layer):
    reg = registry(
        layers={"base": layer, "real": (WINDOWS_LAYER, GZIP)},
        platforms=[{"os": "windows", "architecture": "amd64", "os.version": "10.0.20348.1"}],
    )
    said: list[str] = []
    result = build.oci_pull(f"{reg.ref}:latest", tmp_path / "out", "windows/amd64", ["sdks/flutter/bin/cache/engine.stamp"], report=said.append)
    assert (tmp_path / "out" / "sdks" / "flutter" / "bin" / "cache" / "engine.stamp").is_file() and result["skipped"] == 1
    assert any("skipped, not fetched" in line for line in said)
    assert not any(digest_of(layer[0]) in path for path, _ in reg.requests), "the layer's blob is never requested"
