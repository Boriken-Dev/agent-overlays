"""`leak-check` -- scan a working tree for private material that must not ship.

Usage:
    leak-check [repo] [--plans DIR] [--patterns FILE] [--commits-only]

A command module shipped by this overlay: installing the overlay is what makes
the command exist. A same-named command in the store's own `skills/`
overrides it.

What it looks for
-----------------
* a path into the private notes directory, either slash;
* ``Phase N`` phrasing: a plan's own structure narrated into shipped text;
* a decision-log id, bare (``D<nn>``) or as a wiki link;
* a plan label: ``Plan`` or ``Decision`` followed by a number, ``Design Q``
  and a number, or a "parent plan" or "sub-plan" pointed at ("the ...",
  "see ...", "per ...", in brackets);
* the name of every plan (without ``.md`` when it holds a ``_`` or ``-`` and the repository neither has a file
  or directory of that name nor defines it in code) under the nearest private ``plans/`` directory at
  or above the repository (a linked worktree: its main checkout too), subdirectories included, a plan that is a
  folder with a `README.md` by the folder's name. A distinctive basename is
  a hit; a single generic word is a warning, since a public document may
  legitimately carry that name;
* personal markers (user names, home-directory paths, private repository
  names) and internal-infrastructure rules (host names, private address
  ranges, test accounts, credentials), both read from a machine-local pattern
  file. Nothing personal is built in;
* agent attribution in commit messages: a ``Co-Authored-By:`` trailer, any
  ``*-Session:`` trailer, a "Generated with" footer carrying a link or naming
  an assistant, and a session link.

Unpushed history
----------------
Every file version the unpushed commits add or change is scanned with the same patterns as the tree (a hit is
``commit <id> <path>:<line>: ...``), so a leak fixed by a later commit still counts: the push publishes it. Fix it
by rewriting those commits.

What is not a hit
-----------------
* The bare filename ``AGENTS.md``: a committed, public file that tracked text
  legitimately names.
* The repository's own name. Its git top-level directory's basename (in a
  linked worktree the main checkout's too) and the package names
  ``pyproject.toml``, ``Cargo.toml`` and ``package.json`` declare
  (``-``/``_`` spelt both ways) are blanked, as whole tokens, before
  the personal markers are matched. The header counts them and never prints
  them, since a name may equal a marker.
* A packaging manifest excluding the private directory: in ``pyproject.toml``,
  ``Cargo.toml`` or ``package.json`` a quoted string that is only a ``.agents``
  path pattern (``"/.agents"``, ``".agents/**"``, ...), and in ``MANIFEST.in``
  a ``prune``/``exclude``/``global-exclude``/``recursive-exclude`` line.

The agent store is refused
--------------------------
The store (``$AGENTS_HOME``, else ``~/.agents``), anything inside it, and any
checkout of the store's own git repository is private by design and ships
nowhere, so scanning it is exit 3 with the reason.

Per-repository exemptions
-------------------------
``<repo>/.agents/leak-check.toml`` (private, so never shipped; a worktree
also takes the main checkout's, and ``$AGENTS_PROJECT_ROOT``'s when that is a
checkout of the same repository) may name hit
classes that do not count toward the verdict, in the tree or in commit
messages::

    exempt = ["decision id", "plan label"]

The classes are ``.agents path``, ``'Phase N'``, ``decision id``,
``plan basename`` and ``plan label``; any other name is exit 2. Exempted hits
are still counted per file (``EXEMPT <file>: N <class>``).

A plan's bare name is no hit when the tree itself uses it: a file or folder, a definition or field in code, a
package its manifests or lock files name. ``public_names`` adds the rest, such as a vendor's library a plan was
named after; the plan's file name (``<name>.md``) stays a hit::

    public_names = ["vendor_engine"]

Opt-in: ``allow_model_coauthor``
--------------------------------
Every attribution is a hit unless the same file says otherwise::

    allow_model_coauthor = true

A ``Co-Authored-By:`` trailer is then not a hit, as long as its own line carries no session
identifier (the word "session" anywhere on it). A ``*-Session:`` trailer, a session link and
a "Generated with" footer stay hits, whatever the option says. The option is off when the
key is absent or false, and nothing turns it on but this file.

Strict mode: ``[agents_paths]``
-------------------------------
A ``[agents_paths]`` table in the same file turns on a stricter reading of the ``.agents`` hits::

    [agents_paths]
    allow = ["docs/hooks.md", "crates/providers/**"]

A path into the private store (``.agents/`` followed by ``plans``, ``findings``, ``decisions``, ``kb``,
``tools``, ``references``, ``scratch``, ``reviews``, ``assets``, ``flows``, ``ideas``, ``research``, ``skills``,
``notes``, ``NOTES``, ``TODO`` or ``AGENTS``) is then a ``private store path`` hit in every file, and neither
``exempt`` nor ``allow`` waives it. A plain mention of the directory is still an ``.agents path`` hit, except in
a file matching an ``allow`` glob (``**`` crosses directories, ``*`` does not, a trailing ``/`` means everything
below it): a tool that keeps its own files in a directory of that name may describe it there.

One hit that is not one: ``[[allow]]``
--------------------------------------
Public data can read like a private word (a service's name in a registry copy, "Plan" and a number naming something
else). The same private file lets one text of one class through in the files of one glob::

    [[allow]]
    files  = "data/**"                 # one glob, as `[agents_paths] allow`
    class  = "plan label"              # a class above, "personal marker", or an infra rule's id
    match  = "Plan N"                  # the hit's exact text, N the number (".agents path": `.agents[/<name>]`)
    reason = "the registry's own text" # required

Every other text of the class, and that text in any other file, is still a hit; commit messages have no file and are
not covered. The report counts what each entry allowed (``ALLOWED <n> by leak-check.toml entry <k>``) and warns
``STALE`` for one that matched nothing. A path into the private store is never allowed, nor a credential: an infra
rule that says ``"credential": true``, or whose id holds credential, password, secret, token or key, can be named by
no entry (exit 2).

Public `.agents` convention: ``.leak-check-allow``
--------------------------------------------------
A repository that implements the public agent-folder convention (it reads ``.agents/skills``,
``.agents/AGENTS.md``, ``.agents/mcp_config.json``, ...) names that in its source, tests and docs. It says so in a
COMMITTED ``.leak-check-allow`` at its root (TOML), one ``[[allow]]`` table per justification::

    [[allow]]
    files   = ["src/**", "tests/**", "docs/*.md"]                  # globs, as `[agents_paths] allow`
    phrases = [".agents/skills", ".agents/AGENTS.md", ".agents"]   # exact; `.agents` alone is the bare folder name
    reason  = "the project reads an agent's project folder"        # required

An occurrence of ``.agents`` (with the one path segment after it) is allowed only when its file matches a ``files`` glob
AND its text equals one of the entry's ``phrases``. An occurrence naming a private-store folder (``plans``, ``scratch``,
``references``, ``kb``, ``findings``, ``decisions``, ``tools``, ``bin``, ``overlays``, ``reviews``, ``assets``, ``flows``,
``ideas``, ``research``, ``notes``, ``TODO``), or followed by a glob or brace, is never allowed: a phrase naming one is
exit 2, as is an entry with no ``files``, ``phrases`` or ``reason``. The report counts what each entry allowed
(``ALLOWED <n> by entry <k>: <reason>``) and warns ``STALE`` for a phrase that matched nothing. A commit message has no
file, so there the listed phrases alone decide, and nothing is counted.

The pattern file
----------------
``$AGENTS_AUDIT_PATTERNS``, else ``audit_patterns.local.json`` in the agent
store (``$AGENTS_HOME``, else ``~/.agents``); ``--patterns`` overrides both.
Every key is optional::

    {"personal": ["literal", "..."],
     "public_allowlist": ["https://github.com/<org>"],
     "infra": [{"id": "lab-host",
                "why": "one line: why this must not reach a consumer",
                "regex": "(?<![0-9A-Za-z_])(?:buildhost|labsrv)(?![0-9A-Za-z_])",
                "ignorecase": true}]}

An infra rule that finds credentials may say ``"credential": true`` (see ``[[allow]]``).

``personal`` entries are literal substrings. Each ``public_allowlist`` entry is
blanked from a line before matching, so a published organisation name inside a
URL does not trip a user-name pattern while a real home-directory path still
does. An ``infra`` rule needs ``id`` and ``regex``; give it explicit
boundaries, because a rule that fires on ordinary words gets ignored.

A class of pattern that did not run is reported as INCOMPLETE, never as PASS:
no pattern file, an empty list, a rule whose regex did not compile, or no
plans directory each say so in a banner and in the verdict line.

A tree that ships nowhere
-------------------------
Workspace machinery with no consumer may carry a ``.leak-check-ships-nowhere``
file at its root::

    ships: nowhere
    reason: <one line saying why nothing here reaches a consumer>

Both keys are required. The marker is a claim, and the tool checks it: it is
refused when the tree has a git remote or a packaging manifest at its root. A
refused marker changes nothing. An honoured one still prints every hit, tagged
``[ships-nowhere]``, and only the verdict becomes PASS.

Exit codes
----------
    0  PASS           nothing found
    1  FAIL           hits to judge
    2  usage error, or an unusable exemptions file
    3  CANNOT CHECK   the tree could not be enumerated, held no readable
                      file, or is the agent store

``--gate`` also fails (1) a scan in which a class of pattern did not run, so a
missing pattern file or plans directory cannot read as PASS. ``--install-hook
pre-push`` (or ``pre-commit``) writes a git hook running the gate; skip it with
``git push --no-verify`` or ``AGENTS_LEAK_CHECK_GATE=off``, which the hook logs.

Judge by the exit code. Do not pipe the output through ``tail``: the pipe
returns tail's status and the verdict is lost.

Python 3.9+; standard library and `duho`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from collections import OrderedDict
from typing import Annotated

from duho import Cmd, LoggingArgs, Meta

try:
    import tomllib as _toml
except ImportError:  # Python < 3.11
    try:
        import tomli as _toml  # type: ignore[no-redef]
    except ImportError:
        _toml = None  # type: ignore[assignment]

EXIT_OK = 0
EXIT_HITS = 1
EXIT_USAGE = 2
EXIT_CANNOT_CHECK = 3

OPTOUT_NAME = ".leak-check-ships-nowhere"

# Files that legitimately name what this tool hunts for.
ALLOW_NAME = ".leak-check-allow"
SKIP_NAMES = {".gitignore", OPTOUT_NAME, ALLOW_NAME}

# Evidence, at the tree root, that something packages it. Cargo is handled
# separately: a `[workspace]`-only manifest publishes nothing itself.
SHIPPING_MANIFESTS = (
    "pyproject.toml", "setup.py", "setup.cfg", "package.json", "pubspec.yaml",
    "Gemfile", "composer.json", "go.mod",
)
SHIPPING_MANIFEST_GLOBS = ("*.gemspec", "*.podspec", "*.nuspec")

# Used only by the filesystem walk of last resort, when git cannot be run. It
# is not a substitute for .gitignore, and the mode line says so.
PRUNE_DIRS = {
    ".git", ".agents", ".claude", ".idea", ".vscode", ".venv", ".dart_tool",
    "__pycache__", "node_modules", "target", "_target", "build", "_build",
    "dist", ".pytest_cache", ".mypy_cache", ".ruff_cache",
}

# Preceded by a word character, `.` or `)` it is an attribute access
# (`cfg.agents`, `Set().agents`) or a relative import (`from ..agents`), and
# right after `from ` a relative import of a module named `agents`: not a path.
AGENTS_RE = re.compile(r"(?<![\w.)])(?<!from )\.agents\b")
PHASE_RE = re.compile(r"\bPhase [0-9]+")
# The bare form needs the boundary and exactly two digits, or it fires on
# ordinary identifiers: a register name, a hex literal, `AMD64`.
DECISION_RE = re.compile(r"\[\[D[0-9]{2}\]\]|(?<![0-9A-Za-z_])D[0-9]{2}\b")
# Capitalised and followed by a number: a private plan or decision label. Short
# fix codes are not matched, since they read the same as register names.
# "Design Q<n>" quoted as a form, or followed by the ellipsis of a template, cites nothing; nor does "parent plan"
# or "sub-plan" as the words of a planning tool ("a sub-plan", "its parent plan"), only one pointed at.
PLAN_LABEL_RE = re.compile(r"\b(?:Plan|Decision) [0-9]+\b|(?<!`)\bDesign Q[0-9]+\b(?! \u2026)"
                           r"|(?:\b(?:[Tt]he|[Tt]his|[Ss]ee|[Pp]er) |\()(?:parent plan|sub-plan)\b")

# Packaging manifests whose exclusion lists name `.agents` to keep it out.
MANIFEST_NAMES = {"pyproject.toml", "Cargo.toml", "package.json"}
# A quoted string that is nothing but a `.agents` path pattern (`"/.agents"`,
# `'.agents/**'`, `"!.agents"`, ...); any other text in the string makes it a
# reference.
AGENTS_EXCLUSION_RE = re.compile(r"""(["'])!?(?:\*\*/|\./|/)?\.agents(?:/[*/]*)?\1""")
MANIFEST_IN_EXCLUDE_RE = re.compile(
    r"^\s*(?:prune|exclude|global-exclude|recursive-exclude)(?:\s|$)")

# Per-repository exemptions, read from the repository's private `.agents/`.
EXEMPTIONS_NAME = "leak-check.toml"
# The hit classes a repository may exempt. Personal markers, infra rules and
# attribution trailers are never exemptable.
# `.agents/` followed by one of the private store's directories or files.
PRIVATE_STORE_RE = re.compile(
    r"(?<![\w.)])(?<!from )\.agents[/\\]"
    r"(?:plans|findings|decisions|kb|tools|references|scratch|reviews|assets|flows|ideas|research|skills|notes|"
    r"NOTES|TODO|AGENTS)\b")
PRIVATE_STORE_HIT = "private store path"
EXEMPTABLE = (".agents path", "'Phase N'", "decision id", "plan basename",
              "plan label")
HIT_RE = re.compile(r"^(?P<rel>.+?):(?P<lineno>[0-9]+): (?P<what>.*)$")
# Trailers are anchored to line start: a trailer is a `Key: value` line, and a
# commit that discusses the rule mentions it inline. "Generated with" is
# ordinary English, so it is a hit only with the emoji, a link on the line, or
# a named assistant. The session link is a hit wherever it appears.
TRAILER_RE = re.compile(
    r"^[ \t]*Co-Authored-By[ \t]*:"
    r"|^[ \t]*[A-Za-z][A-Za-z-]*-Session[ \t]*:"
    r"|^[ \t]*\U0001F916[ \t]*Generated with\b"
    r"|^[ \t]*Generated with[ \t][^\n]*(?:\[[^\]]+\]\(|https?://)"
    r"|^[ \t]*Generated with[ \t]+\[?"
    r"(?:Claude|Copilot|Cursor|Codex|ChatGPT|Gemini|Devin|an? AI\b|AI\b)"
    r"|claude\.ai/code/session[_/][A-Za-z0-9]",
    re.MULTILINE | re.IGNORECASE,
)

# The co-author trailer alone, for the opt-in that lets one naming a model through.
COAUTHOR_LINE_RE = re.compile(r"^[ \t]*Co-Authored-By[ \t]*:", re.IGNORECASE)


def attribution_hit(body: str, allow_coauthor: bool = False) -> str | None:
    """The first attribution in a commit message that counts, or None. With
    `allow_coauthor` a co-author trailer does not count unless its own line
    carries the word "session"; no other attribution is ever waived."""
    for match in TRAILER_RE.finditer(body):
        if allow_coauthor and COAUTHOR_LINE_RE.match(match.group(0)):
            line_end = body.find("\n", match.end())
            line = body[match.start():len(body) if line_end < 0 else line_end]
            if "session" not in line.lower():
                continue
        return match.group(0)
    return None


# A basename with an underscore, a hyphen or a digit is distinctive enough that
# a shipped file naming it is citing the plan. A single lowercase word is not.
DISTINCTIVE_RE = re.compile(r"[_\-0-9]")

PATTERNS_ENV = "AGENTS_AUDIT_PATTERNS"
DEFAULT_PATTERNS = (Path(os.environ.get("AGENTS_HOME") or Path.home() / ".agents")
                    / "audit_patterns.local.json")


class CannotCheck(Exception):
    """The tree could not be examined. Never reported as PASS or as FAIL."""


class UsageError(Exception):
    """A configuration the tool refuses to guess about: exit 2."""


def personal_patterns_path(override: str | None) -> Path:
    """The pattern file: the option or the variable (duho folds them into
    `override`), else the agent store's."""
    return Path(override) if override else DEFAULT_PATTERNS


def load_personal_patterns(path: Path) -> tuple[list[str], list[str], str | None]:
    """(markers, allowlist, why-it-is-empty).

    A missing or unreadable file is not an error: it yields no markers and a
    reason, which `main` reports as INCOMPLETE.
    """
    if not path.is_file():
        return [], [], "no pattern file at %s" % path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        return [], [], "could not read %s (%s)" % (path, exc)
    if not isinstance(data, dict):
        return [], [], "%s is not a JSON object" % path
    markers = [str(p) for p in data.get("personal", []) if str(p)]
    allowlist = [str(p) for p in data.get("public_allowlist", []) if str(p)]
    if not markers:
        return [], allowlist, "%s declares no `personal` patterns" % path
    return markers, allowlist, None


def load_infra_rules(path: Path) -> tuple[list[tuple[str, re.Pattern]], str | None,
                                          list[str]]:
    """(rules, why-it-is-empty, broken) for the internal-infrastructure rules.

    `broken` names every rule that could not be used. A rule is never dropped
    silently and never aborts the run.
    """
    if not path.is_file():
        return [], "no pattern file at %s" % path, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        return [], "could not read %s (%s)" % (path, exc), []
    if not isinstance(data, dict):
        return [], "%s is not a JSON object" % path, []

    raw = data.get("infra", [])
    if not isinstance(raw, list) or not raw:
        return [], "%s declares no `infra` rules" % path, []

    rules: list[tuple[str, re.Pattern]] = []
    broken: list[str] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            broken.append("infra[%d] is not an object" % index)
            continue
        rule_id = str(entry.get("id") or "infra[%d]" % index)
        pattern = entry.get("regex")
        if not pattern:
            broken.append("%s has no `regex`" % rule_id)
            continue
        flags = re.IGNORECASE if entry.get("ignorecase") else 0
        try:
            rules.append((rule_id, re.compile(str(pattern), flags)))
        except re.error as exc:
            broken.append("%s: bad regex (%s)" % (rule_id, exc))
    if not rules:
        return [], ("%s declares %d `infra` rule(s), NONE of which compiled"
                    % (path, len(raw))), broken
    return rules, None, broken


def shipping_evidence(repo: Path) -> list[str]:
    """Every sign the tool can see that this tree reaches somebody."""
    evidence: list[str] = []

    out = _git(["-C", str(repo), "remote"])
    if out.returncode == 0:
        remotes = out.stdout.decode("utf-8", "replace").split()
        if remotes:
            evidence.append("git remote(s) configured: %s" % ", ".join(remotes))

    cargo = repo / "Cargo.toml"
    if cargo.is_file():
        try:
            text = cargo.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if re.search(r"(?m)^\s*\[package\]", text):
            evidence.append("Cargo.toml declares [package]")

    for name in SHIPPING_MANIFESTS:
        if (repo / name).is_file():
            evidence.append("packaging manifest: %s" % name)
    for pattern in SHIPPING_MANIFEST_GLOBS:
        for hit in sorted(repo.glob(pattern)):
            evidence.append("packaging manifest: %s" % hit.name)

    return evidence


def read_optout(repo: Path) -> tuple[str, str, list[str]]:
    """(state, reason, problems); state is "absent", "honoured" or "refused"."""
    marker = repo / OPTOUT_NAME
    if not marker.is_file():
        return "absent", "", []
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError as exc:
        return "refused", "", ["%s could not be read (%s)" % (OPTOUT_NAME, exc)]

    fields: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip()

    problems: list[str] = []
    if fields.get("ships", "").lower() != "nowhere":
        problems.append("no `ships: nowhere` line")
    reason = fields.get("reason", "")
    if not reason:
        problems.append("no non-empty `reason:` line -- an exemption with no "
                        "recorded reason is the silent exemption this marker "
                        "exists to prevent")
    problems.extend(shipping_evidence(repo))
    return ("refused" if problems else "honoured"), reason, problems


def find_plans_dir(start: Path) -> Path | None:
    """The nearest private `plans/` directory at or above `start`.

    Upward, because in a workspace of several repositories the plans sit at the
    workspace root, outside every one of them. A linked worktree, which carries no
    `.agents/`, looks at its main checkout before the folders above itself.
    """
    here = start.resolve()
    chain = [here, *here.parents]
    top, common = git_toplevel(here), git_common_dir(here)
    if top is not None and common is not None and common.name == ".git" and common.parent != top:
        at = chain.index(top) + 1
        chain[at:at] = [common.parent, *common.parent.parents]
    for candidate in chain:
        plans = candidate / ".agents" / "plans"
        if plans.is_dir():
            return plans
    return None


def harvest_plan_names(plans_dir: Path) -> tuple[set[str], set[str]]:
    """(distinctive, generic) plan names, from every subdirectory: a file's, and a folder's for
    `<status>/<name>/README.md`. A distinctive name with a `_` or `-` is kept without `.md`, since text often cites a
    plan that way; any other only with it, being an ordinary word."""
    distinctive: set[str] = set()
    generic: set[str] = set()
    for path in plans_dir.rglob("*.md"):
        name = path.stem
        if name.lower() == "readme" and len(path.relative_to(plans_dir).parts) == 3:
            name = path.parent.name.removesuffix(".md")
        if name.lower() in ("readme", "index"):
            continue
        target = distinctive if DISTINCTIVE_RE.search(name) else generic
        target.add(name if "_" in name or "-" in name else name + ".md")
    return distinctive, generic


#: Manifests and lock files: a package one names, outside a comment, is a public name of the tree.
PACKAGE_LISTS = frozenset(("Cargo.toml", "Cargo.lock", "package.json", "package-lock.json", "pubspec.yaml",
                           "pubspec.lock", "pyproject.toml", "uv.lock", "requirements.txt"))


def own_identifiers(repo: Path, files: list[str], names: set[str]) -> set[str]:
    """Those of `names` the tree itself uses, as a file or directory name (`-` and `_` alike: the crate in
    `my-parser/` is `my_parser` in code), a package its manifests or lock files name, or a definition in code
    (a field at the start of its line included), with or without the repository's name in front: citing one
    bare is naming that thing, not the plan."""
    bare = {n for n in names if not n.endswith(".md")}
    if not bare:
        return set()
    parts = {part.split(".")[0].replace("-", "_") for rel in files for part in rel.split("/")}
    found = {name for name in bare if name.replace("-", "_") in parts}
    prefix, name = ("|".join(map(re.escape, some)) for some in (own_names(repo), sorted(bare)))
    defines = re.compile(r"\b(?:def|fn|class|struct|enum|trait|mod|function|const|static|let|var|type)\s+"
                         r"(?:(?:%s)_)?(%s)\b" % (prefix, name))
    field = re.compile(r"^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?(%s)[ \t]*:(?!:)" % name, re.M)
    spelt = {n.replace("-", "_"): n for n in bare}
    package = re.compile(r"(?<![\w-])(%s)(?![\w-])" % "|".join(re.escape(n).replace(r"\-", "_").replace("_", "[-_]")
                                                              for n in sorted(spelt, key=len, reverse=True)))
    for rel in files:
        if rel.rsplit("/", 1)[-1] in PACKAGE_LISTS:
            try:
                lines = (repo / rel).read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            found.update(spelt[m.replace("-", "_")] for line in lines for m in package.findall(line.split("#")[0]))
            continue
        if rel.endswith((".md", ".txt", ".rst")):
            continue
        try:
            text = (repo / rel).read_text(encoding="utf-8")
            found.update(defines.findall(text), field.findall(text))
        except (UnicodeDecodeError, OSError):
            continue
    return found


def alternation(names: set[str]) -> re.Pattern | None:
    """One regex for a basename set, longest first, so the report names the
    longest plan that matched. A name matches as a whole token, with or without `.md`, and not as the stem of
    another file (`name.py`)."""
    if not names:
        return None
    ordered = sorted(names, key=lambda n: (-len(n), n))
    return re.compile(r"(?<![\w-])(?:%s)(?:\.md)?(?![\w-]|\.(?!md\b)\w)" % "|".join(re.escape(n) for n in ordered))


def _git(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True,
                          stdin=subprocess.DEVNULL, **kw)


#: The git hooks `--install-hook` can write, and the line that marks one as its own.
HOOK_NAMES = ("pre-push", "pre-commit")
HOOK_MARK = "# leak-check gate (written by `leak-check --install-hook`)"
#: Set to `off` in the environment of a git command to skip an installed hook; the hook says so.
HOOK_OFF_ENV = "AGENTS_LEAK_CHECK_GATE"


def _hook_command(top: Path, hook: str) -> str:
    quote = lambda text: '"%s"' % text.replace('"', '\\"')
    return "%s %s --gate %s%s" % (quote(Path(sys.executable).as_posix()),
                                  quote(Path(__file__).resolve().as_posix()),
                                  "--pushed " if hook == "pre-push" else "",
                                  quote(top.as_posix()))


def is_git_worktree(repo: Path) -> bool:
    try:
        out = _git(["-C", str(repo), "rev-parse", "--is-inside-work-tree"])
    except OSError:
        return False
    return out.returncode == 0 and out.stdout.strip() == b"true"


def git_toplevel(path: Path) -> Path | None:
    try:
        out = _git(["-C", str(path), "rev-parse", "--show-toplevel"])
    except OSError:
        return None
    text = out.stdout.decode("utf-8", "surrogateescape").strip()
    return Path(text).resolve() if out.returncode == 0 and text else None


def git_common_dir(path: Path) -> Path | None:
    """The repository every worktree of `path` shares (relative output is
    relative to `path`, which is how older git prints it)."""
    try:
        out = _git(["-C", str(path), "rev-parse", "--git-common-dir"])
    except OSError:
        return None
    text = out.stdout.decode("utf-8", "surrogateescape").strip()
    if out.returncode != 0 or not text:
        return None
    common = Path(text)
    return (common if common.is_absolute() else path / common).resolve()


def agents_store() -> Path:
    """The user's agent store: `$AGENTS_HOME`, else `~/.agents`."""
    return Path(os.environ.get("AGENTS_HOME") or Path.home() / ".agents")


def store_refusal(repo: Path) -> str | None:
    """Why `repo` (resolved) is the private agent store, or None.

    The store's git repository counts only when the store is its top level,
    so a store inside some other checkout does not claim that checkout."""
    try:
        store = agents_store().resolve()
    except OSError:
        return None
    if repo == store or store in repo.parents:
        return "%s is the agent store (%s) or lies inside it" % (repo, store)
    if not store.is_dir() or not repo.is_dir() or git_toplevel(store) != store:
        return None
    store_common = git_common_dir(store)
    if store_common is not None and git_common_dir(repo) == store_common:
        return ("%s is a checkout of the agent store's repository (%s)"
                % (repo, store_common))
    return None


def _declared_name(path: Path) -> str | None:
    """The package name a manifest declares, or None if it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
        if path.name == "package.json":
            data = json.loads(text)
            name = data.get("name") if isinstance(data, dict) else None
        else:
            if _toml is None:
                return None
            table = _toml.loads(text).get(
                "project" if path.name == "pyproject.toml" else "package")
            name = table.get("name") if isinstance(table, dict) else None
    except (ValueError, OSError):
        return None
    return name if isinstance(name, str) and name.strip() else None


def own_names(repo: Path) -> list[str]:
    """The names a repository publishes itself under: its top-level
    directory's basename (a linked worktree's main checkout's too) and the
    package names its manifests declare, each with `-`/`_` spelt both ways,
    longest first."""
    top = git_toplevel(repo)
    roots = [repo] if top is None or top == repo else [repo, top]
    names = {(top or repo).name}
    common = git_common_dir(repo)
    if common is not None and common.name == ".git":
        names.add(common.parent.name)
    for root in roots:
        for manifest in sorted(MANIFEST_NAMES):
            path = root / manifest
            if path.is_file():
                names.add(_declared_name(path) or "")
    forms: set[str] = set()
    for name in names:
        name = name.strip()
        forms.update(f for f in (name, name.replace("-", "_"), name.replace("_", "-")) if f)
    return sorted(forms, key=lambda f: (-len(f), f))


def own_names_re(names: list[str]) -> re.Pattern | None:
    """Each name as a whole token, so a short repository name cannot blank
    part of a longer marker."""
    if not names:
        return None
    return re.compile("|".join(r"(?<![0-9A-Za-z])%s(?![0-9A-Za-z])" % re.escape(n)
                               for n in names))


def _origin(repo: Path) -> str:
    out = _git(["-C", str(repo), "config", "--get", "remote.origin.url"])
    return out.stdout.decode("utf-8", "surrogateescape").strip() if out.returncode == 0 else ""


def same_repository(repo: Path, other: Path) -> bool:
    """Whether `other` is a checkout of the repository `repo` is one of: a worktree, or a clone of the same
    or of it."""
    common = git_common_dir(repo)
    if common is None or git_common_dir(other) is None:
        return False
    if git_common_dir(other) == common:
        return True
    origin = _origin(repo)
    if not origin:
        return False
    return origin == _origin(other) or (Path(origin).is_dir() and Path(origin).resolve() == git_toplevel(other))


def exemptions_path(repo: Path) -> Path | None:
    """The private `.agents/leak-check.toml` that governs `repo`: at the target, its git top level, the main
    checkout of a worktree, or `$AGENTS_PROJECT_ROOT` when that is a checkout of the same repository (another
    project's exemptions must never weaken this one's scan)."""
    roots = [repo]
    top = git_toplevel(repo)
    if top is not None:
        roots.append(top)
        common = git_common_dir(repo)
        if common is not None and common.name == ".git":
            roots.append(common.parent)
        project = os.environ.get("AGENTS_PROJECT_ROOT")
        if project and Path(project).is_dir() and same_repository(repo, Path(project).resolve()):
            roots.append(Path(project).resolve())
    candidates = (root / ".agents" / EXEMPTIONS_NAME for root in roots)
    return next((c for c in candidates if c.is_file()), None)


def _read_exemptions_file(repo: Path) -> tuple[dict, Path | None]:
    """(the parsed `exemptions_path` file, its path); ({}, None) when there is none."""
    path = exemptions_path(repo)
    if path is None:
        return {}, None
    if _toml is None:
        raise UsageError("%s cannot be read: no TOML parser (Python below 3.11 "
                         "needs tomli)" % path)
    try:
        return _toml.loads(path.read_text(encoding="utf-8")), path
    except (ValueError, OSError) as exc:
        raise UsageError("%s could not be read (%s)" % (path, exc)) from None


def load_allow_model_coauthor(repo: Path) -> bool:
    """Whether the repository's private `.agents/leak-check.toml` sets
    `allow_model_coauthor = true`. Off unless that key is exactly true."""
    data, path = _read_exemptions_file(repo)
    value = data.get("allow_model_coauthor", False)
    if not isinstance(value, bool):
        raise UsageError("%s: `allow_model_coauthor` must be true or false" % path)
    return value


def load_public_names(repo: Path) -> set[str]:
    """`public_names` of the repository's private `.agents/leak-check.toml`: plan names that are also the name of
    something public its text has to say (a vendor's library). Only the bare name is let through, never `<name>.md`."""
    data, path = _read_exemptions_file(repo)
    names = data.get("public_names", [])
    if not isinstance(names, list) or not all(isinstance(x, str) and x and not x.endswith(".md") for x in names):
        raise UsageError("%s: `public_names` must be a list of names without `.md`" % path)
    return set(names)


def load_exemptions(repo: Path) -> tuple[set[str], Path | None]:
    """(exempt hit classes, the file they came from) from the repository's
    private `.agents/leak-check.toml`, at the target or its git top level."""
    data, path = _read_exemptions_file(repo)
    if path is None:
        return set(), None
    raw = data.get("exempt", [])
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise UsageError("%s: `exempt` must be a list of hit class names" % path)
    unknown = [x for x in raw if x not in EXEMPTABLE]
    if unknown:
        raise UsageError("%s: unknown hit class(es) %s; the known ones are %s"
                         % (path, ", ".join(repr(x) for x in unknown),
                            ", ".join(repr(k) for k in EXEMPTABLE)))
    return set(raw), path


def load_agents_paths(repo: Path) -> list[str] | None:
    """`[agents_paths] allow` of the repository's `.agents/leak-check.toml`: the globs of files that may name the
    directory. None when the table is absent (the ordinary rule); an empty list is strict mode with no allowance."""
    path = exemptions_path(repo)
    if path is None or _toml is None:
        return None
    try:
        data = _toml.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None  # load_exemptions reports an unreadable file
    table = data.get("agents_paths")
    if table is None:
        return None
    allow = table.get("allow", []) if isinstance(table, dict) else None
    unknown = [k for k in table if k != "allow"] if isinstance(table, dict) else []
    if allow is None or not isinstance(allow, list) or not all(isinstance(x, str) for x in allow) or unknown:
        raise UsageError("%s: `[agents_paths]` takes only `allow`, a list of globs" % path)
    return allow


# Folders of the private store: no allow entry may name one, in any file.
NEVER_ALLOWED = frozenset((
    "plans", "scratch", "references", "kb", "findings", "decisions", "tools", "bin", "overlays", "reviews",
    "assets", "flows", "ideas", "research", "notes", "todo"))
# `.agents`, then optionally a separator and one path segment.
OCCURRENCE_RE = re.compile(r"\.agents(?:[/\\]([\w.-]*))?")
# What may follow a bare `.agents/`: anything else (`{kb}`, `*`, `$VAR`) could stand for a private folder.
BARE_TAIL_OK = set(" \t\"'`),;:.>]")
PHRASE_RE = re.compile(r"\.agents(?:/[\w.-]+)?\Z")


def never_allowed(segment: str) -> bool:
    return segment.split(".")[0].lower() in NEVER_ALLOWED


class AllowEntry:
    """One `[[allow]]`: texts of one class of hit in the files its globs match, and how often each was let through."""

    def __init__(self, files: list[str], phrases: list[str], reason: str, cls: str = ".agents path") -> None:
        self.files = [glob_regex(g) for g in files]
        self.phrases = phrases
        self.reason = reason
        self.cls = cls
        self.used = {p: 0 for p in phrases}

    def count(self) -> int:
        return sum(self.used.values())


class AllowFile:
    """Entries of the committed `.leak-check-allow` (which occurrences of `.agents` are the public convention) or of
    the private `leak-check.toml` (`load_private_allow`)."""

    def __init__(self, path: Path, entries: list[AllowEntry]) -> None:
        self.path = path
        self.entries = entries

    def allows(self, rel: str, cls: str, text: str) -> bool:
        """Whether an entry lets this hit of class `cls` in `rel` through; counted on the entry."""
        rel = rel.replace("\\", "/")
        for entry in self.entries:
            if entry.cls == cls and text in entry.used and any(g.match(rel) for g in entry.files):
                entry.used[text] += 1
                return True
        return False

    def unallowed(self, rel: str | None, line: str) -> int:
        """Occurrences of `.agents` in `line` that no entry allows; allowed ones are counted on their entry.
        With no `rel` (a commit message) the phrases alone decide, and nothing is counted."""
        if rel is not None:
            rel = rel.replace("\\", "/")
        left = 0
        for m in AGENTS_RE.finditer(line):
            occ = OCCURRENCE_RE.match(line, m.start())
            segment = occ.group(1)
            phrase: str | None
            if segment is None:
                phrase = ".agents"
            else:
                segment = segment.rstrip(".")
                if segment:
                    phrase = None if never_allowed(segment) else ".agents/" + segment
                else:  # `.agents/` alone: the folder, unless something follows that could be a name
                    tail = line[occ.end():occ.end() + 1]
                    phrase = ".agents" if (not tail or tail in BARE_TAIL_OK) else None
            entry = None
            if phrase is not None:
                entry = next((e for e in self.entries
                              if phrase in e.used and (rel is None or any(g.match(rel) for g in e.files))), None)
            if entry is None:
                left += 1
            elif rel is not None:
                entry.used[phrase] += 1
        return left


def load_allow(repo: Path) -> AllowFile | None:
    """`.leak-check-allow` at the target or its git top level; UsageError when it is malformed."""
    candidates = [repo / ALLOW_NAME]
    top = git_toplevel(repo)
    if top is not None and top != repo:
        candidates.append(top / ALLOW_NAME)
    path = next((c for c in candidates if c.is_file()), None)
    if path is None:
        return None
    if _toml is None:
        raise UsageError("%s cannot be read: no TOML parser (Python below 3.11 needs tomli)" % path)
    try:
        data = _toml.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise UsageError("%s could not be read (%s)" % (path, exc)) from None
    raw = data.get("allow")
    if set(data) != {"allow"} or not isinstance(raw, list) or not raw \
            or not all(isinstance(e, dict) for e in raw):
        raise UsageError("%s: expected one or more [[allow]] tables and nothing else" % path)
    entries: list[AllowEntry] = []
    for i, e in enumerate(raw, 1):
        where = "%s: [[allow]] #%d" % (path, i)
        if set(e) - {"files", "phrases", "reason"}:
            raise UsageError("%s takes only `files`, `phrases` and `reason`" % where)
        files, phrases, reason = e.get("files"), e.get("phrases"), e.get("reason")
        for key, val in (("files", files), ("phrases", phrases)):
            if not isinstance(val, list) or not val or not all(isinstance(x, str) and x for x in val):
                raise UsageError("%s: `%s` must be a non-empty list of strings" % (where, key))
        if not isinstance(reason, str) or not reason.strip():
            raise UsageError("%s: `reason` is required: an allowance with no recorded reason is a silent exemption"
                             % where)
        phrases = [p.replace("\\", "/") for p in phrases]
        for p in phrases:
            if not PHRASE_RE.match(p):
                raise UsageError("%s: phrase %r must be `.agents` or `.agents/<one name>`" % (where, p))
            if p != ".agents" and never_allowed(p.split("/", 1)[1]):
                raise UsageError("%s: phrase %r names a folder of the private store, which is never allowed"
                                 % (where, p))
        entries.append(AllowEntry(files, phrases, reason.strip()))
    return AllowFile(path, entries)


#: A rule whose id holds one of these, or that says `"credential": true`, finds credentials: nothing allows its hits.
CREDENTIAL_WORDS = ("credential", "password", "secret", "token", "key")
#: The built-in classes an entry of the private file may name, beside the infra rule ids.
ALLOWABLE = EXEMPTABLE + ("personal marker",)


def infra_ids(patterns: Path) -> tuple[set[str], set[str]]:
    """(every infra rule id of the pattern file, those that find credentials); empty when it cannot be read, which
    `load_infra_rules` reports."""
    try:
        raw = json.loads(patterns.read_text(encoding="utf-8")).get("infra", [])
        rules = [(str(e.get("id") or "infra[%d]" % i), e.get("credential")) for i, e in enumerate(raw)
                 if isinstance(e, dict)]
    except (ValueError, OSError, AttributeError, TypeError):
        return set(), set()
    credential = {rule for rule, flag in rules if flag is True or any(w in rule.lower() for w in CREDENTIAL_WORDS)}
    return {rule for rule, _ in rules}, credential


def load_private_allow(repo: Path, patterns: Path) -> AllowFile | None:
    """The `[[allow]]` tables of the repository's private `leak-check.toml`: `files` (a glob), `class` (of
    `ALLOWABLE`, or an infra rule's id), `match` (the exact text of the hit) and `reason`. UsageError on a malformed
    one, and on one that would allow a path into the private store or a credential."""
    data, path = _read_exemptions_file(repo)
    raw = data.get("allow")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(e, dict) for e in raw):
        raise UsageError("%s: `allow` must be [[allow]] tables" % path)
    ids, credential = infra_ids(patterns)
    entries: list[AllowEntry] = []
    for i, e in enumerate(raw, 1):
        where = "%s: [[allow]] #%d" % (path, i)
        if set(e) != {"files", "class", "match", "reason"} or not all(isinstance(v, str) and v.strip()
                                                                     for v in e.values()):
            raise UsageError("%s takes `files`, `class`, `match` and `reason`, each a non-empty string" % where)
        cls, match = e["class"], e["match"]
        if cls == PRIVATE_STORE_HIT:
            raise UsageError("%s: a path into the private store is never allowed" % where)
        if cls in credential or (cls not in ALLOWABLE and any(w in cls.lower() for w in CREDENTIAL_WORDS)):
            raise UsageError("%s: %r is a credential rule, and a credential is never allowed" % (where, cls))
        if cls not in ALLOWABLE and ids and cls not in ids:
            raise UsageError("%s: unknown class %r; the built-in ones are %s, else an infra rule's id"
                             % (where, cls, ", ".join(repr(k) for k in ALLOWABLE)))
        if cls == ".agents path":
            match = match.replace("\\", "/")
            if not PHRASE_RE.match(match) or (match != ".agents" and never_allowed(match.split("/", 1)[1])):
                raise UsageError("%s: `match` must be `.agents` or `.agents/<one name>`; a folder of the private store "
                                 "is never allowed" % where)
        entries.append(AllowEntry([e["files"]], [match], e["reason"].strip(), cls))
    return AllowFile(path, entries)


def glob_regex(pattern: str) -> re.Pattern:
    """`**` crosses directories, `*` and `?` do not, a trailing `/` means everything below it."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def hit_class(hit: str) -> str | None:
    """The exemptable class of a tree hit (`"<rel>:<lineno>: <what>"`)."""
    match = HIT_RE.match(hit)
    if not match:
        return None
    what = match.group("what")
    for cls in EXEMPTABLE:
        if what == cls or what.startswith(cls + " "):
            return cls
    return None


def split_exempt(hits: list[str], commit_hits: list[tuple[str, str, str]],
                 exempt: set[str]):
    """(kept tree hits, kept commit hits, {where: {class: count}} exempted)."""
    counts: OrderedDict[str, OrderedDict[str, int]] = OrderedDict()
    kept: list[str] = []
    for hit in hits:
        cls = hit_class(hit)
        if cls in exempt:
            where = HIT_RE.match(hit).group("rel")
            per = counts.setdefault(where, OrderedDict())
            per[cls] = per.get(cls, 0) + 1
        else:
            kept.append(hit)
    kept_commits: list[tuple[str, str, str]] = []
    for sha, kind, text in commit_hits:
        if kind in exempt:
            per = counts.setdefault("commit %s" % sha, OrderedDict())
            per[kind] = per.get(kind, 0) + 1
        else:
            kept_commits.append((sha, kind, text))
    return kept, kept_commits, counts


def agents_reference(name: str, line: str) -> bool:
    """Whether `line` of a file called `name` names the private directory,
    leaving out a packaging manifest's own exclusion of it."""
    if name == "MANIFEST.in" and MANIFEST_IN_EXCLUDE_RE.match(line):
        return False
    if name in MANIFEST_NAMES:
        line = AGENTS_EXCLUSION_RE.sub("", line)
    return AGENTS_RE.search(line) is not None


def _git_input(args: list[str], data: bytes) -> bytes:
    out = subprocess.run(["git", *args], input=data, capture_output=True)
    if out.returncode != 0:
        raise CannotCheck("git %s failed: %s" % (args[-2], out.stderr.decode("utf-8", "replace").strip()))
    return out.stdout


def _split0(blob: bytes) -> list[str]:
    return [f for f in blob.decode("utf-8", "surrogateescape").split("\0") if f]


def walk_filesystem(repo: Path) -> list[str]:
    found = []
    stack = [repo]
    while stack:
        current = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name not in PRUNE_DIRS:
                    stack.append(entry)
            elif entry.is_file():
                found.append(entry.relative_to(repo).as_posix())
    return found


def enumerate_files(repo: Path) -> tuple[list[str], str]:
    """Every file a reviewer would consider, and the mode that found them.

    Tracked and untracked, ignore rules honoured: a file just written is
    untracked, and that is where a new leak is likeliest.
    """
    if not repo.is_dir():
        raise CannotCheck("no such directory: %s" % repo)

    if is_git_worktree(repo):
        out = _git(["-C", str(repo), "ls-files", "--cached", "--others",
                    "--exclude-standard", "-z"])
        if out.returncode != 0:
            raise CannotCheck("git ls-files failed: %s"
                              % out.stderr.decode("utf-8", "replace").strip())
        return sorted(_split0(out.stdout)), (
            "git working tree (tracked AND untracked, .gitignore honoured)")

    # Not a repository: a scratch bare index still applies the tree's own
    # .gitignore files.
    scratch = None
    try:
        scratch = tempfile.mkdtemp(prefix="leakchk-")
        gitdir = str(Path(scratch) / "scratch.git")
        init = _git(["init", "--bare", "-q", gitdir])
        if init.returncode == 0:
            out = _git(["--git-dir", gitdir, "--work-tree", str(repo),
                        "ls-files", "--others", "--exclude-standard", "-z"])
            if out.returncode == 0:
                return sorted(_split0(out.stdout)), (
                    "working tree via a scratch git index "
                    "(NOT a git repository; .gitignore honoured)")
    except OSError:
        pass
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)

    return sorted(walk_filesystem(repo)), (
        "filesystem walk (NOT a git repository, and git could not be used: "
        "NO ignore rules applied, only a built-in prune list)")


def unpushed_commits(repo: Path, revs: tuple[str, ...] = ()) -> set[str]:
    """Commits reachable from HEAD (or `revs`) and from no remote-tracking branch: what the
    next push would publish (every commit, when there is no remote)."""
    out = _git(["-C", str(repo), "rev-list", "HEAD", *revs, "--not", "--remotes"])
    if out.returncode != 0:
        return set()
    return set(out.stdout.decode("ascii", "replace").split())


def pushed_revs(lines: str) -> tuple[str, ...]:
    """The local object ids in what git gives a pre-push hook (`<ref> <id> <ref> <id>` lines); a deletion's
    all-zero id is left out."""
    fields = (line.split() for line in lines.splitlines())
    return tuple(f[1] for f in fields if len(f) == 4 and f[1].strip("0"))


def unpushed_blobs(repo: Path, revs: tuple[str, ...] = ()) -> list[tuple[str, dict[str, bytes]]]:
    """(commit, {path: content}) for every file the unpushed commits added or changed, oldest first: a later
    commit that takes a leak out again does not take it out of what the push publishes."""
    out = _git(["-C", str(repo), "-c", "core.quotePath=off", "-c", "log.showRoot=true", "log", "--reverse",
                "--raw", "-c", "--no-renames", "--no-abbrev", "--format=%x01%H", "HEAD", *revs,
                "--not", "--remotes"])
    if out.returncode != 0:  # no commits yet
        return []
    found: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    commit = ""
    for line in out.stdout.decode("utf-8", "surrogateescape").split("\n"):
        if line.startswith("\x01"):
            commit = line[1:].strip()
        elif line.startswith(":"):
            meta, _, path = line.partition("\t")
            parents = len(meta) - len(meta.lstrip(":"))
            fields = meta.lstrip(":").split(" ")
            mode, blob = fields[parents], fields[2 * parents + 1]
            # Not a link, not a submodule, not a deletion.
            if mode.startswith("100") and blob.strip("0") and (blob, path) not in seen:
                seen.add((blob, path))
                found.append((commit, blob, path))
    if not found:
        return []
    batch = _git_input(["-C", str(repo), "cat-file", "--batch"],
                       "".join("%s\n" % blob for blob in sorted({b for _, b, _ in found})).encode("ascii"))
    contents: dict[str, bytes] = {}
    at = 0
    while at < len(batch):
        end = batch.index(b"\n", at)
        header = batch[at:end].split()
        at = end + 1
        if len(header) == 3:
            size = int(header[2])
            contents[header[0].decode("ascii")] = batch[at:at + size]
            at += size + 1
    commits: OrderedDict[str, dict[str, bytes]] = OrderedDict()
    for commit, blob, path in found:
        if blob in contents:
            commits.setdefault(commit, {})[path] = contents[blob]
    return list(commits.items())


def history_hits(repo: Path, tree_hits: list[str], revs: tuple[str, ...], scan) -> tuple[list[str], int]:
    """(hits `commit <id> <path>:<line>: <what>`, blobs scanned) in what the unpushed commits add. `scan(paths,
    load)` is `scan_tree` over them; a hit the tree already reports for that path is not repeated."""
    def key(hit: str) -> tuple[str, str]:
        match = HIT_RE.match(hit)
        return (match.group("rel"), match.group("what")) if match else (hit, "")

    known = {key(hit) for hit in tree_hits}
    hits: list[str] = []
    scanned = 0
    for commit, files in unpushed_blobs(repo, revs):
        scanned += len(files)
        for hit in scan(list(files), files.get):
            if key(hit) not in known:
                known.add(key(hit))
                hits.append("commit %s %s" % (commit[:12], hit))
    return hits, scanned


def scan_commits(repo: Path, plan_re=None, full: bool = False,
                 allow_coauthor: bool = False,
                 allow: AllowFile | None = None,
                 revs: tuple[str, ...] = ()) -> tuple[list[tuple[str, str, str]], int, int]:
    """Commit messages: every one for attribution trailers, and the unpushed
    ones (every one with ``full``) for the tree's private-note patterns too --
    a pushed message can only be fixed by rewriting history.

    (hits as (sha, kind, matched text), commits examined, commits checked for
    the private-note patterns)."""
    out = _git(["-C", str(repo), "log", "--format=%x01%H%x02%B", "HEAD", *revs])
    if out.returncode != 0:  # no commits yet
        return [], 0, 0
    unpushed = None if full else unpushed_commits(repo, revs)
    hits: list[tuple[str, str, str]] = []
    examined = checked = 0
    for record in out.stdout.decode("utf-8", "replace").split("\x01"):
        if not record.strip():
            continue
        examined += 1
        sha, _, body = record.partition("\x02")
        sha = sha.strip()
        attribution = attribution_hit(body, allow_coauthor)
        if attribution:
            hits.append((sha[:12], "session trailer", attribution))
        if unpushed is not None and sha not in unpushed:
            continue
        checked += 1
        for kind, pattern in ((".agents path", AGENTS_RE), ("'Phase N'", PHASE_RE),
                              ("decision id", DECISION_RE), ("plan label", PLAN_LABEL_RE),
                              ("plan basename", plan_re)):
            match = pattern.search(body) if pattern is not None else None
            if match and kind == ".agents path" and allow is not None and not allow.unallowed(None, body):
                match = None
            if match:
                hits.append((sha[:12], kind, match.group(0)))
    return hits, examined, checked


def allowlist_forms(allowlist: list[str]) -> list[str]:
    """Each allowlisted string plus the spellings it takes in the wild, longest
    first: shields.io badge text escapes `-` as `--`, and a JNI symbol writes
    a dotted package with `_` (escaping its own `_` as `_1`)."""
    forms: list[str] = []
    for allowed in allowlist:
        for form in (allowed, allowed.replace("-", "--"),
                     allowed.replace("_", "_1").replace(".", "_")):
            if form and form not in forms:
                forms.append(form)
    return sorted(forms, key=len, reverse=True)


def scan_tree(repo: Path, files: list[str], plan_re, generic_re,
              personal: list[str] | None = None,
              allowlist: list[str] | None = None,
              infra: list[tuple[str, re.Pattern]] | None = None,
              own: list[str] | None = None,
              agents_allow: list[str] | None = None,
              allow: AllowFile | None = None,
              load=None,
              private: AllowFile | None = None):
    """(hits, warnings, files read, files skipped). `load(rel)` gives a file's bytes in place of the tree's.

    `allow` is the committed `.leak-check-allow` (`load_allow`) and `private` the entries of the repository's own
    `leak-check.toml` (`load_private_allow`); both count what they allow on their entries.

    `agents_allow` is `[agents_paths] allow` (None: the ordinary rule, see `load_agents_paths`).

    `own` is the repository's own names (`own_names`), blanked before the
    personal markers are matched: a repository naming itself publishes only
    its own name."""
    hits: list[str] = []
    warnings: list[str] = []
    personal = personal or []
    allowlist = allowlist_forms(allowlist or [])
    infra = infra or []
    own_re = own_names_re(own or [])
    allow_res = [glob_regex(g) for g in (agents_allow or [])]
    read = 0
    skipped = 0

    def standing(rel: str, cls: str, matches) -> "re.Match | None":
        """The first of a line's matches that no private entry allows; every allowed one is counted."""
        left = [m for m in matches if private is None or not private.allows(rel, cls, m.group(0))]
        return left[0] if left else None

    for rel in files:
        path = repo / rel
        if path.name in SKIP_NAMES:
            continue
        if load is None and (not path.is_file() or path.is_symlink()):
            continue
        try:
            text = path.read_text(encoding="utf-8") if load is None else load(rel).decode("utf-8")
        except (UnicodeDecodeError, OSError):
            skipped += 1  # binary or unreadable
            continue
        read += 1
        for lineno, line in enumerate(text.splitlines(), 1):
            where = "%s:%d" % (rel, lineno)
            probe = line
            if personal or infra:
                # One allowlist for both classes, blanked before matching.
                for allowed in allowlist:
                    probe = probe.replace(allowed, "")
            if personal:
                personal_probe = own_re.sub("", probe) if own_re else probe
                for marker in personal:
                    if marker in personal_probe and standing(
                            rel, "personal marker", re.finditer(re.escape(marker), personal_probe)):
                        hits.append("%s: personal marker %r" % (where, marker))
            for rule_id, rule_re in infra:
                match = standing(rel, rule_id, rule_re.finditer(probe))
                if match:
                    hits.append("%s: internal infra [%s] %r"
                                % (where, rule_id, match.group(0)))
            if agents_reference(path.name, line):
                shown = line
                if path.name in MANIFEST_NAMES:
                    shown = AGENTS_EXCLUSION_RE.sub("", line)
                store = agents_allow is not None and PRIVATE_STORE_RE.search(line) is not None
                entries = allow.entries if allow is not None else []
                if private is not None and not store:  # nothing of the private file waives a path into the store
                    entries = entries + [e for e in private.entries if e.cls == ".agents path"]
                if entries and AllowFile(None, entries).unallowed(rel, shown) == 0:
                    pass
                elif store:
                    hits.append("%s: %s" % (where, PRIVATE_STORE_HIT))
                elif not any(rx.match(rel.replace("\\", "/")) for rx in allow_res):
                    hits.append("%s: .agents path" % where)
            if standing(rel, "'Phase N'", PHASE_RE.finditer(line)):
                hits.append("%s: 'Phase N'" % where)
            match = standing(rel, "decision id", DECISION_RE.finditer(line))
            if match:
                hits.append("%s: decision id %r" % (where, match.group(0)))
            match = standing(rel, "plan label", PLAN_LABEL_RE.finditer(line))
            if match:
                hits.append("%s: plan label %r" % (where, match.group(0)))
            if plan_re:
                match = standing(rel, "plan basename", plan_re.finditer(line))
                if match:
                    hits.append("%s: plan basename %r" % (where, match.group(0)))
            if generic_re:
                match = standing(rel, "plan basename", generic_re.finditer(line))
                if match:
                    warnings.append("%s: generic plan basename %r "
                                    "(judge: may be a real public filename)"
                                    % (where, match.group(0)))
    return hits, warnings, read, skipped


class LeakCheck(LoggingArgs, Cmd):
    """Scan a working tree and its commit messages for private material that must not ship."""

    _parsername_ = "leak-check"

    repo: Path = Path(".")
    "Repository or directory to scan (default: the current directory)."
    ("repo",)

    plans: str = ""
    "Plans directory to harvest basenames from (default: the nearest one at or above the repo)."
    ("--plans",)

    patterns: Annotated[str, Meta(env=PATTERNS_ENV)] = ""
    "Machine-local pattern file (default: $AGENTS_AUDIT_PATTERNS, else the agent store's)."
    ("--patterns",)

    commits_only: bool = False
    "Scan only commit messages, skipping the tree."
    ("--commits-only",)

    gate: bool = False
    ("Make the verdict binding: a scan in which a class of pattern did not run (INCOMPLETE) "
     "fails, exit 1, instead of passing.")
    ("--gate",)

    install_hook: str = ""
    ("Write a git hook (`pre-push` or `pre-commit`) that runs this scan with --gate and "
     "blocks the git operation on a failure. An existing hook that this did not write "
     "is never replaced.")
    ("--install-hook",)

    pushed: bool = False
    ("Also scan what is being pushed, read from standard input as git gives it to a pre-push hook "
     "(the installed one passes this).")
    ("--pushed",)

    full: bool = False
    ("Check every commit message for private-note patterns, not only the commits "
     "not yet pushed (trailers are checked in all of them either way).")
    ("--full", "--all")

    def __call__(self) -> int:
        repo = Path(self.repo).resolve()
        if self.install_hook:
            return self._install_hook(repo)
        print("repo:     %s" % repo)
        refusal = store_refusal(repo)
        if refusal:
            print("mode:     CANNOT CHECK")
            print("\nCANNOT CHECK: %s." % refusal)
            print("The agent store is private by design and ships nowhere; "
                  "leak-check checks what ships. Run it on a repository that "
                  "publishes something.")
            return EXIT_CANNOT_CHECK
        try:
            self._exempt, self._exempt_path = load_exemptions(repo)
            self._allow_coauthor = load_allow_model_coauthor(repo)
            public = load_public_names(repo)
            patterns_file = personal_patterns_path(self.patterns or None)
            private = load_private_allow(repo, patterns_file)
        except UsageError as exc:
            print("exempt:   UNUSABLE -- %s" % exc, file=sys.stderr)
            return EXIT_USAGE
        if self._allow_coauthor:
            print("coauthor: Co-Authored-By trailers allowed (allow_model_coauthor); "
                  "session identifiers and links still count")
        if self._exempt_path is not None:
            print("exempt:   %s (from %s)"
                  % (", ".join(c for c in EXEMPTABLE if c in self._exempt) or "nothing",
                     self._exempt_path))
        optout_state, optout_reason, optout_problems = self._optout(repo)

        if self.plans:
            plans_dir: Path | None = Path(self.plans).resolve()
            if not plans_dir.is_dir():
                print("plans:    NOT A DIRECTORY: %s" % plans_dir, file=sys.stderr)
                return EXIT_USAGE
        else:
            plans_dir = find_plans_dir(repo)
        distinctive: set[str] = set()
        generic: set[str] = set()
        if plans_dir:
            distinctive, generic = harvest_plan_names(plans_dir)
        print("plans:    %s" % (plans_dir if plans_dir else "NONE FOUND"))
        try:
            used = own_identifiers(repo, enumerate_files(repo)[0], distinctive) if distinctive else set()
        except CannotCheck:
            used = set()  # reported by the tree scan
        used |= public & distinctive
        distinctive = (distinctive - used) | {name + ".md" for name in used}

        if self.commits_only:
            return self._commit_messages(repo, alternation(distinctive))

        personal, allowlist, personal_gap = load_personal_patterns(patterns_file)
        print("personal: %s"
              % (personal_gap if personal_gap
                 else "%d marker(s) from %s (%d allowlisted)"
                      % (len(personal), patterns_file, len(allowlist))))
        infra, infra_gap, infra_broken = load_infra_rules(patterns_file)
        print("infra:    %s"
              % (infra_gap if infra_gap
                 else "%d rule(s) from %s: %s"
                      % (len(infra), patterns_file,
                         ", ".join(rule_id for rule_id, _ in infra))))
        for problem in infra_broken:
            print("infra:    RULE DID NOT COMPILE -- %s" % problem)
        # Counted, never listed: a repository's name may equal a private marker.
        own = own_names(repo)
        print("own name: %d name(s) allowlisted for personal markers "
              "(the repository's own, not printed)" % len(own))

        try:
            files, mode = enumerate_files(repo)
        except CannotCheck as exc:
            print("mode:     CANNOT CHECK")
            print("\nCANNOT CHECK: %s" % exc)
            print("This is exit %d, not %d and not %d: nothing was examined, and "
                  "that must not be readable as either answer."
                  % (EXIT_CANNOT_CHECK, EXIT_OK, EXIT_HITS))
            return EXIT_CANNOT_CHECK
        print("mode:     %s" % mode)

        try:
            agents_allow = load_agents_paths(repo)
        except UsageError as exc:
            print("exempt:   UNUSABLE -- %s" % exc, file=sys.stderr)
            return EXIT_USAGE
        try:
            allow = load_allow(repo)
        except UsageError as exc:
            print("allow:    UNUSABLE -- %s" % exc, file=sys.stderr)
            return EXIT_USAGE
        if allow is not None:
            print("allow:    %d entr%s from %s" % (len(allow.entries), "y" if len(allow.entries) == 1 else "ies",
                                                    allow.path))
        if private is not None:
            print("allow:    %d entr%s from %s" % (len(private.entries), "y" if len(private.entries) == 1 else "ies",
                                                    private.path))
        hits, warnings, read, skipped = scan_tree(
            repo, files, alternation(distinctive), alternation(generic),
            personal, allowlist, infra, own=own, agents_allow=agents_allow, allow=allow, private=private)
        commit_hits: list[tuple[str, str, str]] = []
        commits = checked = blobs = 0
        if is_git_worktree(repo):
            revs = pushed_revs(sys.stdin.read()) if self.pushed else ()
            commit_hits, commits, checked = scan_commits(
                repo, alternation(distinctive), self.full, self._allow_coauthor, allow, revs)
            # An allowance's counts are about the tree, so history counts on its own copy.
            history_allow = load_allow(repo)
            history_private = load_private_allow(repo, patterns_file)

            def scan(paths, load):
                return scan_tree(repo, paths, alternation(distinctive), None, personal, allowlist, infra,
                                 own=own, agents_allow=agents_allow, allow=history_allow, load=load,
                                 private=history_private)[0]

            try:
                added, blobs = history_hits(repo, hits, revs, scan)
            except CannotCheck as exc:
                print("\nCANNOT CHECK: %s" % exc)
                return EXIT_CANNOT_CHECK
            hits += added
        hits, commit_hits, exempted = split_exempt(hits, commit_hits, self._exempt)

        print("files:    %d listed, %d read, %d skipped (binary or unreadable)"
              % (len(files), read, skipped))
        print("patterns: .agents path + 'Phase N' + decision ids + plan labels, "
              "%d plan basenames (%d strict, %d generic->warn), "
              "%d personal marker(s), %d infra rule(s)"
              % (len(distinctive) + len(generic), len(distinctive), len(generic),
                 len(personal), len(infra)))
        print(self._commits_line(commits, checked))
        print("history:  %d file version(s) added by unpushed commits scanned" % blobs)
        print()

        tag = "[ships-nowhere] " if optout_state == "honoured" else ""
        for line in hits:
            print("%s%s" % (tag, line))
        for sha, kind, text in commit_hits:
            print("%scommit %s: %s %r" % (tag, sha, kind, text))
        self._print_exempted(exempted)
        allowed_total = self._print_allowed(allow, "entry", warnings)
        private_total = self._print_allowed(private, "%s entry" % EXEMPTIONS_NAME, warnings)
        for line in warnings:
            print("WARN %s%s" % (tag, line))
        if optout_state == "refused":
            self._print_refusal(optout_problems)

        # A class that did not run must not read as a class that found nothing:
        # say it in a banner, and again in the verdict line.
        empty: list[str] = []
        if not distinctive and not generic:
            empty.append("plan basenames")
        if not personal:
            empty.append("personal markers")
        if not infra:
            empty.append("internal-infrastructure rules")
        elif infra_broken:
            empty.append("%d infra rule(s) that did not compile" % len(infra_broken))
        if read == 0:
            empty.append("files")
        if empty:
            self._print_incomplete(empty, plans_dir, patterns_file, personal_gap,
                                   infra_gap, infra_broken)

        if read == 0:
            print("\nCANNOT CHECK: 0 readable files under %s" % repo)
            return EXIT_CANNOT_CHECK

        total = len(hits) + len(commit_hits)
        suffix = ""
        if warnings:
            suffix += " [%d warning%s]" % (len(warnings), "" if len(warnings) == 1 else "s")
        suffix += self._exempt_suffix(exempted)
        for total_by, name in ((allowed_total, ALLOW_NAME), (private_total, EXEMPTIONS_NAME)):
            if total_by:
                suffix += " [%d occurrence%s allowed by %s]" % (total_by, "" if total_by == 1 else "s", name)
        if empty:
            suffix += " [INCOMPLETE: %s not checked]" % ", ".join(empty)
        if total and optout_state == "honoured":
            print("\nPASS%s [%d hit%s NOT counted: %s -- %s]"
                  % (suffix, total, "" if total == 1 else "s", OPTOUT_NAME,
                     optout_reason))
            return EXIT_OK
        if total:
            print("\nFAIL (%d hits)%s" % (total, suffix))
            return EXIT_HITS
        if empty and self.gate:
            print("\nFAIL (gate: a class of pattern did not run)%s" % suffix)
            return EXIT_HITS
        print("\nPASS%s" % suffix)
        return EXIT_OK

    def _install_hook(self, repo: Path) -> int:
        if self.install_hook not in HOOK_NAMES:
            print("error: --install-hook takes one of: %s" % ", ".join(HOOK_NAMES),
                  file=sys.stderr)
            return EXIT_USAGE
        found = _git(["-C", str(repo), "rev-parse", "--show-toplevel"])
        if found.returncode:
            print("error: %s is not inside a git work tree" % repo, file=sys.stderr)
            return EXIT_USAGE
        top = Path(found.stdout.decode("utf-8", "replace").strip())
        path_out = _git(["-C", str(top), "rev-parse", "--path-format=absolute",
                         "--git-path", "hooks/" + self.install_hook])
        if path_out.returncode:
            print("error: git could not name the hooks directory", file=sys.stderr)
            return EXIT_USAGE
        hook = Path(path_out.stdout.decode("utf-8", "replace").strip())
        if hook.exists() and HOOK_MARK not in hook.read_text(encoding="utf-8", errors="replace"):
            print("error: %s exists and was not written by leak-check; add the command "
                  "below to it yourself, or remove it:\n  %s"
                  % (hook, _hook_command(top, self.install_hook)), file=sys.stderr)
            return EXIT_USAGE
        hook.parent.mkdir(parents=True, exist_ok=True)
        body = "\n".join([
            "#!/bin/sh",
            HOOK_MARK,
            "# Remove this file to drop the gate. `git %s --no-verify` skips it once." % (
                "push" if self.install_hook == "pre-push" else "commit"),
            'if [ "$%s" = off ]; then' % HOOK_OFF_ENV,
            '  echo "leak-check: gate skipped (%s=off)" >&2' % HOOK_OFF_ENV,
            "  exit 0",
            "fi",
            "exec " + _hook_command(top, self.install_hook),
            ""])
        with open(hook, "w", encoding="utf-8", newline="") as handle:
            handle.write(body)
        if os.name != "nt":
            hook.chmod(hook.stat().st_mode | 0o111)
        print("hook:     %s runs `leak-check --gate`" % hook)
        return EXIT_OK

    def _optout(self, repo: Path) -> tuple[str, str, list[str]]:
        """Read the ships-nowhere marker and report what was decided about it."""
        state, reason, problems = read_optout(repo)
        if state == "honoured":
            print("optout:   %s -- %s" % (OPTOUT_NAME, reason))
        elif state == "refused":
            print("optout:   %s REFUSED (see below)" % OPTOUT_NAME)
        else:
            print("optout:   none")
        return state, reason, problems

    def _commits_line(self, commits: int, checked: int) -> str:
        return ("commits:  %d examined for session trailers, %d %s for private-note "
                "patterns%s" % (commits, checked, "(all)" if self.full else "unpushed",
                               "" if self.full else " (--full checks every commit)"))

    def _commit_messages(self, repo: Path, plan_re=None) -> int:
        """`--commits-only`: the commit-message scan alone.

        For a repository that tracks text about the private notes on purpose,
        where the tree scan would drown the commit-message signal.
        """
        if not is_git_worktree(repo):
            print("mode:     CANNOT CHECK")
            print("\nCANNOT CHECK: not a git repository, so there are no commit "
                  "messages to scan: %s" % repo)
            return EXIT_CANNOT_CHECK
        try:
            allow = load_allow(repo)
        except UsageError as exc:
            print("allow:    UNUSABLE -- %s" % exc, file=sys.stderr)
            return EXIT_USAGE
        hits, commits, checked = scan_commits(repo, plan_re, self.full,
                                              self._allow_coauthor, allow)
        _, hits, exempted = split_exempt([], hits, self._exempt)
        print("mode:     commit messages only (tree scan SKIPPED)")
        print(self._commits_line(commits, checked))
        print()
        if commits == 0:
            print("CANNOT CHECK: 0 commits under %s" % repo)
            return EXIT_CANNOT_CHECK
        for sha, kind, text in hits:
            print("commit %s: %s %r" % (sha, kind, text))
        self._print_exempted(exempted)
        suffix = self._exempt_suffix(exempted)
        if hits:
            print("\nFAIL (%d hits)%s [commit messages only; the tree was NOT "
                  "scanned]" % (len(hits), suffix))
            return EXIT_HITS
        print("\nPASS%s [commit messages only; the tree was NOT scanned]" % suffix)
        return EXIT_OK

    @staticmethod
    def _print_allowed(allow: AllowFile | None, by: str, warnings: list[str]) -> int:
        """Say what each entry allowed, add a STALE warning for what matched nothing, and return the total."""
        if allow is None:
            return 0
        total = 0
        public = allow.path.name == ALLOW_NAME
        for k, entry in enumerate(allow.entries, 1):
            named = (lambda p: p) if public else (lambda p: "%s %r" % (entry.cls, p))
            if entry.count():
                total += entry.count()
                print("ALLOWED %d by %s %d: %s (%s)" % (
                    entry.count(), by, k, entry.reason,
                    ", ".join("%s x%d" % (named(p), n) for p, n in entry.used.items() if n)))
            for p, n in entry.used.items():
                if not n:
                    warnings.append("STALE %s: entry %d %s matched nothing in its files"
                                    % (allow.path.name, k, "phrase %r" % p if public else named(p)))
        return total

    @staticmethod
    def _print_exempted(exempted) -> None:
        """One line per file (or commit): what the exemptions kept out of the
        verdict, counted by class."""
        for where, per in exempted.items():
            print("EXEMPT %s: %s" % (where, ", ".join(
                "%d %s" % (n, cls) for cls, n in per.items())))

    def _exempt_suffix(self, exempted) -> str:
        total = sum(sum(per.values()) for per in exempted.values())
        if not total:
            return ""
        return " [%d hit%s exempt by %s]" % (total, "" if total == 1 else "s",
                                             self._exempt_path)

    @staticmethod
    def _print_refusal(problems: list[str]) -> None:
        print()
        print("!" * 72)
        print("!! %s IS PRESENT AND WAS REFUSED. This run is exactly what it"
              % OPTOUT_NAME)
        print("!! would have been with no marker at all: the hits above stand "
              "and the")
        print("!! verdict below is unchanged. Reason(s):")
        for problem in problems:
            print("!!   - %s" % problem)
        print("!" * 72)

    @staticmethod
    def _print_incomplete(empty: list[str], plans_dir: Path | None,
                          patterns_file: Path, personal_gap: str | None,
                          infra_gap: str | None, infra_broken: list[str]) -> None:
        print()
        print("!" * 72)
        for what in empty:
            if what == "internal-infrastructure rules":
                print("!! NO INTERNAL-INFRASTRUCTURE RULES WERE LOADED -- %s."
                      % infra_gap)
                print("!! That class did NOT run: host names, private address "
                      "ranges, test")
                print("!! accounts and credentials were not looked for. Add an "
                      "`infra` list to")
                print("!! %s" % patterns_file)
                print("!! (or point --patterns / $%s at a file that has one)."
                      % PATTERNS_ENV)
            elif what.endswith("that did not compile"):
                print("!! AN INFRA RULE DID NOT COMPILE, so that rule did NOT "
                      "run. The verdict")
                print("!! below covers the rules that did and nothing about "
                      "these:")
                for problem in infra_broken:
                    print("!!   - %s" % problem)
            elif what == "personal markers":
                print("!! NO PERSONAL MARKERS WERE LOADED -- %s." % personal_gap)
                print("!! That class did NOT run: user names, home-directory "
                      "paths and private")
                print("!! repository names were not looked for. Point "
                      "--patterns (or $%s)" % PATTERNS_ENV)
                print("!! at a file, or write one at %s." % DEFAULT_PATTERNS)
            elif what == "plan basenames":
                print("!! NO PLAN BASENAMES WERE HARVESTED"
                      + (" from %s." % plans_dir if plans_dir
                         else " -- no plans directory exists at or above this "
                              "repo."))
                print("!! That half of the check did NOT run. The verdict "
                      "below says nothing about")
                print("!! plan filenames. Pass --plans <dir> if the plans live "
                      "somewhere else.")
            else:
                print("!! NOT ONE FILE WAS READ. There is nothing here this "
                      "tool can check.")
        print("!" * 72)


if __name__ == "__main__":
    from duho import main as _duho_main

    raise SystemExit(_duho_main(LeakCheck))
