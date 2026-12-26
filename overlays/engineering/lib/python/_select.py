"""Test-file selection for a gate step: which test files a branch's changes reach, and the `slow` list.

Two selectors, both a step's `select` table, both pure over the changed paths and the files on disk:

* `dart = "app"`: the Dart or Flutter tests under that folder that import a changed file, its own or of a package the
  app takes by `path:` (one level of `lib` between),
  or are themselves changed, or name a changed asset or golden; all of them after a `pubspec`, `l10n.yaml` or
  `.arb` change. The run command holds `{tests}`, replaced by the files relative to the folder.
* `map = [{ match = REGEX, test = TEMPLATE }]`: a changed path matching a regex is tested by the file its template
  names (backreferences `\\1`), when that file exists. The run command holds `{test}`, `{test_dir}` and `{test_stem}`.

`exclude = [GLOB, ...]` leaves the files a glob matches out of a `dart` selection and `only = [GLOB, ...]` keeps just those
(a glob is matched against the path relative to the `dart` folder, `*` crossing `/`, a leading `**/` also matching none).

`batch = N` (default 60) splits the Dart files over several runs of the step; a `map` step runs once per file.

Standard library only.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
from pathlib import Path
from typing import Any

from _affected import AffectedError

DART_LIT = re.compile(r"""['"]([^'"]+)['"]""")
DART_STMT = re.compile(r"^\s*(?:import|export|part)\s+([^;]+);", re.M)
DART_ALL = ("pubspec.yaml", "pubspec.lock", "l10n.yaml")
# Folders of the Dart project whose files are neither tests nor what a test names.
DART_NOT_ASSETS = ("build/", "tool/", "web_noise/", "native/")


class Slow:
    """The `slow_file` list: a bare entry is a libtest `--skip` filter; `flutter: x_test.dart` leaves a test file out
    and `flutter: some name` leaves the tests of that name out. `#` starts a comment."""

    def __init__(self, rust: list[str], dart_files: list[str], dart_names: list[str]) -> None:
        self.rust, self.dart_files, self.dart_names = rust, dart_files, dart_names

    @classmethod
    def read(cls, path: Path) -> "Slow":
        rust, files, names = [], [], []
        for line in path.read_text(encoding="utf-8").splitlines():
            entry = line.split("#", 1)[0].strip()
            if not entry:
                continue
            if entry.startswith("flutter:"):
                entry = entry[len("flutter:"):].strip()
                (files if entry.endswith(".dart") else names).append(entry)
            else:
                rust.append(entry)
        return cls(rust, files, names)

    def name_regex(self) -> str:
        """A regular expression matching every test name but the slow ones; empty when no name is listed."""
        if not self.dart_names:
            return ""
        return "^(?!.*(?:" + "|".join(re.escape(n) for n in self.dart_names) + ")).*"


# --- Dart ----------------------------------------------------------------------------------------------------


def _norm(path: str) -> str:
    parts: list[str] = []
    for seg in path.split("/"):
        if seg == "..":
            parts and parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return "/".join(parts)


def dart_packages(app: Path) -> dict[str, str]:
    """name -> the folder relative to `app` (`""` for the app, `../x` beside it) of the app and of each package its
    `pubspec.yaml` takes by `path:` from the same repository."""
    text = (app / "pubspec.yaml").read_text(encoding="utf-8")
    found = {re.search(r"^name:\s*(\S+)", text, re.M).group(1): ""}
    for name, path in re.findall(r"^  ([a-z0-9_]+):\s*(?:#.*)?\n    path:\s*[\"']?([^\s\"'#]+)", text, re.M):
        if not Path(path).is_absolute() and (app / path / "pubspec.yaml").is_file():
            found[name] = posixpath.normpath(path)
    return found


def dart_graph(app: Path, exports: dict[str, set[str]] | None = None) -> dict[str, set[str]]:
    """file -> the files of the project it imports, relative to `app`, for every Dart file under lib/ and test/ and under
    the lib/ of a package beside the app (`dart_packages`). `exports` is given what each file exports."""
    packages = dart_packages(app)
    edges: dict[str, set[str]] = {}
    for sub in ("lib", "test", *(f"{folder}/lib" for folder in packages.values() if folder)):
        for path in (app / sub).rglob("*.dart"):
            rel = posixpath.join(sub, path.relative_to(app / sub).as_posix())
            found = set()
            for whole in DART_STMT.finditer(path.read_text(encoding="utf-8", errors="replace")):
                for lit in DART_LIT.findall(whole.group(1)):
                    name, _, rest = lit.removeprefix("package:").partition("/")
                    if lit.startswith("package:"):
                        if name not in packages:
                            continue
                        target = posixpath.join(packages[name], "lib", rest)
                    elif lit.endswith(".dart") and not lit.startswith("dart:"):
                        target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), lit))
                    else:
                        continue
                    found.add(target)
                    if exports is not None and whole.group(0).lstrip().startswith("export"):
                        exports.setdefault(rel, set()).add(target)
            edges[rel] = found
    return edges


def dart_tests(app: Path, appfiles: list[str], why: list[str]) -> list[str]:
    """The test files under `app` the changed files (relative to `app`) reach. A file that exports a changed one has changed
    for whoever imports it."""
    exports: dict[str, set[str]] = {}
    edges = dart_graph(app, exports)
    tests = sorted(k for k in edges if k.startswith("test/") and k.endswith("_test.dart"))
    if any(f in DART_ALL or "l10n" in f.split("/") or f.endswith(".arb") for f in appfiles):
        why.append("flutter: pubspec or l10n changed: every test")
        return tests
    chosen: set[str] = set()
    changed = {f for f in appfiles if f.endswith(".dart")}
    for f in sorted(changed):
        if f in tests:
            chosen.add(f)
            why.append(f"flutter: {f} changed")
    while passed_on := {k for k, v in exports.items() if v & changed} - changed:
        changed |= passed_on
    first = {k for k, v in edges.items() if v & changed}  # a file that imports a changed one
    for t in tests:
        direct, via = edges[t] & changed, edges[t] & first
        if direct:
            chosen.add(t)
            why.append(f"flutter: {t} imports {sorted(direct)[0]}")
        elif via:
            chosen.add(t)
            why.append(f"flutter: {t} imports {sorted(via)[0]}, which imports a changed file")
    texts: dict[str, str] = {}

    def text(t: str) -> str:
        return texts.setdefault(t, (app / t).read_text(encoding="utf-8", errors="replace"))

    for f in appfiles:
        if f.endswith(".dart") or f.startswith(DART_NOT_ASSETS) or not f.startswith(("test/", "assets/", "lib/")):
            continue
        golden = f.endswith(".png") and f.startswith("test/")
        found = False
        for t in tests:
            if Path(f).name in text(t) or (Path(f).stem in text(t) and golden):
                chosen.add(t)
                found = True
                why.append(f"flutter: {t} names {f}")
        if golden and not found:
            chosen.update(t for t in tests if "matchesGoldenFile" in text(t) or "olden" in text(t))
            why.append(f"flutter: golden {f} is named by no test: every golden test")
    return sorted(chosen)


def _glob(path: str, pattern: str) -> bool:
    if fnmatch.fnmatchcase(path, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])


def filter_tests(files: list[str], select: dict[str, Any]) -> list[str]:
    """`files` without the `exclude` globs' matches and, when `only` is given, with just the `only` globs' matches."""
    for key in ("exclude", "only"):
        if not isinstance(select.get(key, []), list):
            raise AffectedError(f"select.{key} must be a list of globs")
    only, exclude = select.get("only"), select.get("exclude") or []
    return [f for f in files
            if not any(_glob(f, g) for g in exclude) and (only is None or any(_glob(f, g) for g in only))]


# --- map -----------------------------------------------------------------------------------------------------


def mapped_tests(top: Path, rules: list[dict[str, str]], changed: list[str]) -> list[str]:
    """The files the `map` rules name for the changed paths, that exist; in sorted order, once each."""
    found: set[str] = set()
    for path in changed:
        for rule in rules:
            try:
                hit = re.fullmatch(rule["match"], path)
            except re.error as error:
                raise AffectedError(f"select.map: {rule['match']!r} is not a regular expression: {error}") from None
            if hit:
                test = hit.expand(rule["test"])
                if (top / test).is_file():
                    found.add(test)
    return sorted(found)


# --- the step ------------------------------------------------------------------------------------------------


def _argv(run: Any) -> list[str]:
    import shlex
    return list(run) if isinstance(run, list) else shlex.split(run)


def expand(step: dict[str, Any], top: Path, changed: list[str], slow: Slow | None, why: list[str], *,
           full: bool = False) -> list[dict[str, Any]]:
    """The concrete steps for a step with `select`: none when no test is reached. `top` is the repository top level."""
    select = step["select"]
    argv = _argv(step["run"])
    skipped: set[str] = set(slow.dart_files) if slow and not full else set()
    if select.get("dart"):
        folder = select["dart"].strip("/")
        prefix = folder + "/"
        app = top / folder
        if full:
            files = sorted(k for k in dart_graph(app) if k.startswith("test/") and k.endswith("_test.dart"))
        else:
            beside = tuple(f"{top_rel}/" for name in dart_packages(app).values() if name
                           if not (top_rel := posixpath.normpath(posixpath.join(folder, name))).startswith(".."))
            files = dart_tests(app, [posixpath.relpath(f, folder) for f in changed if f.startswith((prefix, *beside))], why)
        files = [t for t in filter_tests(files, select) if Path(t).name not in skipped]
        regex = slow.name_regex() if slow and not full else ""
        if "{tests}" not in argv:
            raise AffectedError("`select.dart` needs `{tests}` in the step's run")
        runs = [(files[i:i + select.get("batch", 60)]) for i in range(0, len(files), select.get("batch", 60))]
        out = []
        for n, batch in enumerate(runs, 1):
            i = argv.index("{tests}")
            new = argv[:i] + (["--name", regex] if regex else []) + batch + argv[i + 1:]
            out.append({**step, "run": new, "name": step["name"] if len(runs) == 1 else f"{step['name']}_{n}"})
        why.append(f"flutter: {len(files)} test files selected for {step['name']}")
        return out
    if select.get("map"):
        files = mapped_tests(top, select["map"], changed)
        out = []
        for path in files:
            p = Path(path)
            repl = {"{test}": path, "{test_dir}": p.parent.as_posix(), "{test_stem}": p.stem}
            new = argv
            for key, value in repl.items():
                new = [a.replace(key, value) for a in new]
            out.append({**step, "run": new, "name": f"{step['name']}_{p.stem}"})
        return out
    raise AffectedError("`select` needs `dart` or `map`")
