"""Rebuild and publish Flutter's web SDK using a published base engine.

Usage:
    flutter_web_sdk.py build --source CHECKOUT --base-engine HASH --out ZIP
        [--rev REV] [--dart-sdk DIR] [--base-zip ZIP] [--packages FILE]
        [--target OWNER/REPO]
    flutter_web_sdk.py publish --base-engine HASH --source-branch BRANCH
        --source-commit SHA --web-zip ZIP [--target OWNER/REPO] [--tree DIR] [--dry-run]
    flutter_web_sdk.py engine-id --base-engine HASH --source-commit SHA

Build uses the prebuilt host Dart SDK (default CHECKOUT/bin/cache/dart-sdk),
the committed web sources (LF line ends on every platform), and the base release's
web zip. The seven library rewrites and five compiler invocations follow
flutter/web_sdk/BUILD.gn. CanvasKit and flutter.js are copied from the base zip. The patch must leave their inputs
unchanged. --packages can point to the Dart source checkout's package config.
Otherwise args 2.7.0 and path 1.9.1 are resolved from the installed pub cache.
Run under a build-slot wrapper to serialize builds on a shared machine.

The engine ID is SHA-1 of the ASCII string "flutter-web-sdk:<base>:<commit>".
Publish copies the base release's manifest entries, remapping the engine path
and replacing flutter-web-sdk.zip. The source commit is the web source commit,
before updating bin/internal/engine.version to the derived ID.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("flutter_artifacts", HERE / "flutter_artifacts.py")
artifacts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(artifacts)


def run(args, cwd=None):
    subprocess.run([str(arg) for arg in args], cwd=cwd, check=True)


def engine_id(base, commit):
    for value in (base, commit):
        if len(value) != 40 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError(f"expected 40 lowercase hex digits: {value}")
    return hashlib.sha1(f"flutter-web-sdk:{base}:{commit}".encode("ascii")).hexdigest()


def base_zip(a, work):
    tag = f"engine-{a.base_engine}"
    path = f"{artifacts.PREFIX}/{a.base_engine}/flutter-web-sdk.zip"
    if a.base_zip:
        return Path(a.base_zip).resolve()
    entries = artifacts.read_manifest(a.target, tag)
    sha, size, asset = entries[path]
    dest = work / "base.zip"
    if artifacts.download(f"https://github.com/{a.target}/releases/download/{tag}/{asset}", dest) != (sha, size):
        raise ValueError("base web SDK differs from release manifest")
    return dest


def package_config(a, work, dart):
    if a.packages:
        return Path(a.packages).resolve()
    package = work / "rewriter"
    package.mkdir()
    (package / "pubspec.yaml").write_text(
        "name: web_sdk_rewriter\nenvironment:\n  sdk: '>=3.3.0 <4.0.0'\n"
        "dependencies:\n  args: 2.7.0\n  path: 1.9.1\n", encoding="utf-8", newline="\n",
    )
    run([dart, "pub", "get", "--offline"], cwd=package)
    return package / ".dart_tool" / "package_config.json"


def rewrite(engine, web, work, dart, packages):
    ui = engine / "lib/web_ui/lib"
    # The published SDK also contains the unreferenced copies under ui/src and _engine/engine/skwasm.
    libraries = [
        ("ui", ui, None, False),
        ("ui_web", ui / "ui_web/src/ui_web", ui / "ui_web/src/ui_web.dart", True),
        ("engine", ui / "src/engine", ui / "src/engine.dart", False),
        ("skwasm_stub", ui / "src/engine/skwasm/skwasm_stub", ui / "src/engine/skwasm/skwasm_stub.dart", False),
        ("skwasm_impl", ui / "src/engine/skwasm/skwasm_impl", ui / "src/engine/skwasm/skwasm_impl.dart", False),
    ]
    for name in ("web_test_fonts", "web_locale_keymap"):
        root = engine / "third_party" / name / "lib"
        libraries.append((name, root / name, root / f"{name}.dart", False))
    for name, input_dir, api, public in libraries:
        dest = web / "lib" / (name if public or api is None else f"_{name}")
        args = [dart, f"--packages={packages}", engine / "web_sdk/sdk_rewriter.dart",
                f"--build-dir={work}", f"--input-dir={input_dir}{os.sep}",
                f"--output-dir={dest}", "--depfile", work / f"{name}.d", "--stamp", work / f"{name}.stamp"]
        args += ["--ui"] if api is None else [f"--library-name={name}", f"--api-file={api}"]
        if public:
            args += ["--public"]
        run(args, cwd=work)
    shutil.copyfile(engine / "web_sdk/libraries.json", web / "libraries.json")


def compile_sdk(web, work, sdk, aot, packages):
    common = ["--multi-root-scheme", "org-dartlang-sdk",
              "--multi-root", web.as_uri(), "--libraries-file", "org-dartlang-sdk:///libraries.json",
              "--multi-root", sdk.parent.as_uri()]
    libs = ["dart:core", "dart:ui", "dart:ui_web", "dart:_engine", "dart:_web_locale_keymap"]
    snapshots = sdk / "bin/snapshots"
    (web / "kernel").mkdir()
    for target, filename in (("dart2js", "dart2js_platform.dill"),
                             ("dart2wasm", "dart2wasm_platform.dill"), ("ddc", "ddc_outline.dill")):
        flags = (["--summary-only", "--include-unsupported-platform-library-stubs"] if target == "ddc"
                 else ["--no-summary-only", "--null-environment"])
        skwasm = "dart:_skwasm_impl" if target == "dart2wasm" else "dart:_skwasm_stub"
        sources = [item for lib in libs[:4] + [skwasm, libs[4]] for item in ("--source", lib)]
        run([aot, snapshots / "kernel_worker_aot.dart.snapshot", *flags, "--target", target,
             "--packages-file", packages.as_uri(), *common, "--output", web / "kernel" / filename,
             *sources], cwd=work)
    for mode in ("stable", "canary"):
        dest = web / "kernel/ddc" / mode
        dest.mkdir(parents=True)
        run([aot, snapshots / "dartdevc_aot.dart.snapshot", "--compile-sdk",
             *libs[:4], "dart:_skwasm_stub", libs[4], "--no-summarize", "--packages", packages.as_uri(),
             *common, "--multi-root-output-path", ".", "--inline-source-map", "-DFLUTTER_WEB_USE_SKIA=true",
             "--modules", "ddc", "-o", (dest / "dart_sdk.js").relative_to(work).as_posix(),
             *(["--canary"] if mode == "canary" else [])],
            cwd=work)
        normalize_ddc_paths(dest / "dart_sdk.js", work)


def normalize_ddc_paths(js, work):
    """Make DDC's generated source locations match the published SDK layout."""
    source_map = js.with_suffix(".js.map")
    original = source_map.read_bytes()
    sources = json.loads(original)["sources"]
    # On Windows DDC resolves the multi-root output path under the absolute build directory.
    # Its relative URIs then contain that directory in both the JS and the map.
    root = work.as_posix().split(":", 1)[-1].lstrip("/") + "/"
    prefix = next((s.split(root, 1)[0] + root for s in sources if root in s), None)
    if prefix is None:
        return
    old = prefix.encode("utf-8")
    new = b"../../../../"
    updated = original.replace(old, new)
    code = js.read_bytes().replace(old, new)
    code = code.replace(f"sourceMapSize: {len(original) - 1}".encode(),
                        f"sourceMapSize: {len(updated) - 1}".encode())
    source_map.write_bytes(updated)
    js.write_bytes(code)


def build(a):
    source = Path(a.source).resolve()
    sdk = Path(a.dart_sdk).resolve() if a.dart_sdk else source / "bin/cache/dart-sdk"
    suffix = ".exe" if os.name == "nt" else ""
    dart, aot = (sdk / f"bin/{name}{suffix}" for name in ("dart", "dartaotruntime"))
    revision = subprocess.check_output(["git", "-C", str(source), "rev-parse", a.rev], text=True).strip()
    deps = subprocess.check_output(["git", "-C", str(source), "show", f"{revision}:DEPS"], encoding="utf-8")
    dart_revision = re.search(r"'dart_revision':\s*'([0-9a-f]{40})'", deps)
    if not dart_revision or (sdk / "revision").read_text(encoding="ascii").strip() != dart_revision[1]:
        raise ValueError("Dart SDK revision differs from the source checkout's DEPS")
    with tempfile.TemporaryDirectory(prefix="flutter-web-sdk-") as tmp:
        work = Path(tmp)
        archive = work / "source.zip"
        # The committed line ends: git archive otherwise applies the machine's core.autocrlf and core.eol.
        run(["git", "-C", source, "-c", "core.eol=lf", "-c", "core.autocrlf=false", "archive", "--format=zip",
             "-o", archive, revision, "engine/src/flutter/web_sdk", "engine/src/flutter/lib/web_ui/lib",
             "engine/src/flutter/third_party/web_test_fonts/lib", "engine/src/flutter/third_party/web_locale_keymap/lib"])
        with zipfile.ZipFile(archive) as z:
            z.extractall(work / "source")
        web = work / "flutter_web_sdk"
        web.mkdir()
        with zipfile.ZipFile(base_zip(a, work)) as z:
            for name in z.namelist():
                if name.startswith(("canvaskit/", "flutter_js/")):
                    z.extract(name, web)
        packages = package_config(a, work, dart)
        rewrite(work / "source/engine/src/flutter", web, work, dart, packages)
        compile_sdk(web, work, sdk, aot, packages)
        out = Path(a.out).resolve()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for path in sorted(web.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(web).as_posix())
        print(f"{out}: {out.stat().st_size} bytes sha256 {artifacts.sha256_file(out)} (source {revision})")


def patched_manifest(base, engine, branch, commit, entries, web_zip):
    """Return the new manifest and the corresponding base release entries."""
    prefix = f"{artifacts.PREFIX}/{base}/"
    web_path = prefix + "flutter-web-sdk.zip"
    if web_path not in entries:
        raise ValueError("base manifest has no flutter-web-sdk.zip")
    result, origins = {}, {}
    for path, (sha, size, asset) in entries.items():
        dest = f"{artifacts.PREFIX}/{engine}/" + path[len(prefix):] if path.startswith(prefix) else path
        if path == web_path:
            sha, size = artifacts.sha256_file(web_zip), web_zip.stat().st_size
        result[dest] = (sha, size, artifacts.asset_name(dest))
        origins[dest] = path
    lines = [f"# Flutter engine {engine}, base engine {base}.",
             f"# Replaced flutter-web-sdk.zip from {branch} at {commit}.",
             "# Other artifacts are byte-identical to the base release.",
             "# path (under the storage base URL)\tsha256\tsize\tasset"]
    lines += [f"{p}\t{s}\t{n}\t{a}" for p, (s, n, a) in sorted(result.items())]
    return result, origins, "\n".join(lines) + "\n"


def publish(a):
    engine = engine_id(a.base_engine, a.source_commit)
    base_tag, tag = f"engine-{a.base_engine}", f"engine-{engine}"
    web_zip = Path(a.web_zip).resolve()
    with zipfile.ZipFile(web_zip) as z:
        required = {"libraries.json", "kernel/dart2js_platform.dill", "kernel/dart2wasm_platform.dill",
                    "kernel/ddc_outline.dill", "kernel/ddc/stable/dart_sdk.js", "kernel/ddc/canary/dart_sdk.js"}
        if required - set(z.namelist()) or z.testzip() is not None:
            raise ValueError("web SDK zip is incomplete or corrupt")
    base = artifacts.read_manifest(a.target, base_tag)
    entries, origins, manifest = patched_manifest(a.base_engine, engine, a.source_branch, a.source_commit, base, web_zip)
    print(f"{tag}: {len(entries)} artifacts, source {a.source_branch} at {a.source_commit}")
    if a.dry_run:
        print(manifest, end="")
        return
    gh = artifacts.gh
    found = gh("release", "view", tag, "-R", a.target, "--json", "assets,isDraft", check=False)
    if found.returncode:
        gh("release", "create", tag, "-R", a.target, "--target", a.source_commit, "--draft",
           "--title", f"Flutter engine {engine}",
           "--notes", "\n".join(manifest.splitlines()[:3]))
        assets = {}
        draft = True
    else:
        release = json.loads(found.stdout)
        draft = release["isDraft"]
        assets = {asset["name"]: asset for asset in release["assets"]}
    if not draft:
        # A published derived ID identifies one set of immutable artifact bytes.
        expected = {asset: (sha, size) for sha, size, asset in entries.values()}
        encoded = manifest.encode("utf-8")
        expected["MANIFEST.txt"] = (hashlib.sha256(encoded).hexdigest(), len(encoded))
        if all(assets.get(name, {}).get("digest") == f"sha256:{sha}" and
               assets[name]["size"] == size for name, (sha, size) in expected.items()):
            print(f"{tag} is already published with the same manifest and artifacts")
            return
        raise ValueError(f"published release {tag} differs from the requested artifacts")
    with tempfile.TemporaryDirectory(prefix="flutter-web-publish-") as tmp:
        work = Path(tmp)
        for path, (sha, size, asset) in sorted(entries.items()):
            have = assets.get(asset, {})
            if have.get("digest") == f"sha256:{sha}" and have.get("size") == size:
                print(f"have {path}", flush=True)
                continue
            dest = work / asset
            origin = origins[path]
            if origin.endswith("/flutter-web-sdk.zip"):
                shutil.copyfile(web_zip, dest)
            else:
                cached = Path(a.tree) / origin
                if cached.is_file() and cached.stat().st_size == size and artifacts.sha256_file(cached) == sha:
                    shutil.copyfile(cached, dest)
                else:
                    base_asset = base[origin][2]
                    artifacts.download(f"https://github.com/{a.target}/releases/download/{base_tag}/{base_asset}", dest)
            if dest.stat().st_size != size or artifacts.sha256_file(dest) != sha:
                raise ValueError(f"artifact differs from manifest: {path}")
            gh("release", "upload", tag, str(dest), "-R", a.target, "--clobber")
            dest.unlink()
            print(f"uploaded {path}", flush=True)
        mf = work / "MANIFEST.txt"
        mf.write_text(manifest, encoding="utf-8", newline="\n")
        gh("release", "upload", tag, str(mf), "-R", a.target, "--clobber")
        gh("release", "edit", tag, "-R", a.target, "--draft=false")
    print(f"https://github.com/{a.target}/releases/tag/{tag}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build", description="Build the web SDK from the committed sources, with LF line ends on every platform.")
    p.add_argument("--source", required=True)
    p.add_argument("--base-engine", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--dart-sdk")
    p.add_argument("--base-zip")
    p.add_argument("--packages")
    p.add_argument("--target", default=artifacts.TARGET)
    p = sub.add_parser("engine-id")
    p.add_argument("--base-engine", required=True)
    p.add_argument("--source-commit", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--base-engine", required=True)
    p.add_argument("--source-branch", required=True)
    p.add_argument("--source-commit", required=True)
    p.add_argument("--web-zip", required=True)
    p.add_argument("--target", default=artifacts.TARGET)
    p.add_argument("--tree", default=Path.home() / ".cache/flutter_artifacts/tree")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "build":
        build(a)
    elif a.cmd == "engine-id":
        print(engine_id(a.base_engine, a.source_commit))
    else:
        publish(a)


if __name__ == "__main__":
    main()
