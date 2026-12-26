"""`records` -- SQL-like query, update, edit, move and remove over any folder of
frontmatter-Markdown records (``plans/``, ``findings/``, ``decisions/``, ``kb/``, ...).

Every file has YAML frontmatter for structured fields/attributes and Markdown context
after the frontmatter. No ``INDEX.md`` is used.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

from duho import Cli, Cmd, LoggingArgs, main as _duho_main


def _resolve_lib_dir() -> Path:
    import os
    for env_key in ("ENGINEERING_OVERLAY_ROOT", "AOS_OVERLAY_ROOT"):
        val = os.environ.get(env_key)
        if val and (Path(val) / "lib" / "python").is_dir():
            return Path(val) / "lib" / "python"
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "lib" / "python"
        if candidate.is_dir():
            return candidate
    return here.parents[2] / "lib" / "python"


def _load_sibling(mod_name: str, filename: str):
    path = _resolve_lib_dir() / filename
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "__file__", None) == str(path):
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


_ScopeBase = _load_sibling("_engineering_scope", "_scope.py").StandaloneScopeArgs  # type: ignore[misc, assignment]


if str(_resolve_lib_dir()) not in sys.path:
    sys.path.insert(0, str(_resolve_lib_dir()))


_rec = _load_sibling("_engineering_records", "_records.py")
_closing = _load_sibling("_closing", "_closing.py")
CloseArgs = _load_sibling("_close_args", "_close_args.py").CloseArgs
FolderStore = _rec.FolderStore
coerce_attr_value = _rec.coerce_attr_value
fail = _rec.fail
format_query_result = _rec.format_query_result
open_provider = _rec.open_provider
load_provider_settings = _rec.load_provider_settings
ProviderStore = _rec.ProviderStore


def _out(text: str) -> None:
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "ascii"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding))


_STATUS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _status_word(raw: str) -> str:
    word = raw.strip().lower()
    if not _STATUS_RE.match(word):
        raise fail("a status is one word (letters, digits, `-`, `_`), not %r" % (raw,))
    return word


def _refuse_closing(folder: Path, status: Any) -> None:
    """`add` and `set` never close a record: `mv` does, with evidence."""
    if folder.name != "decisions" and _status_word(str(status)) in _closing.CLOSING:
        raise fail("%r closes a record: use `records mv` with --commit, --owner or --moved-to" % str(status))


def _parse_kv(pairs: "list[str]") -> "dict[str, Any]":
    out: "dict[str, Any]" = {}
    for pair in pairs:
        if "=" not in pair:
            raise fail("expected KEY=VALUE, got %r" % (pair,))
        key, raw = pair.split("=", 1)
        key = key.strip()
        if not key:
            raise fail("empty key in %r" % (pair,))
        out[key] = coerce_attr_value(raw)
    return out


def _plans() -> Any:
    return _load_sibling("_engineering_plans", "_plans.py")


class Records(LoggingArgs, Cli):
    """Query and manage folders of YAML-frontmatter Markdown records."""

    _parsername_ = "records"

    class _Base(_ScopeBase):
        folder: Path = Path(".")
        "Folder of Markdown records (or a name under <scope>/.agents/, e.g. findings, decisions)."
        ("folder",)

        def store(self) -> Any:
            """The folder's store, or the tracker's when `records.toml` names a provider for this folder."""
            local = self.folder_store()
            agents_root = self.resolve_scope().agents_root if hasattr(self, "resolve_scope") else local.root.parent
            key = Path(self.folder).name
            if str(load_provider_settings(agents_root, key).get("provider", "markdown")).lower() != "markdown":
                return ProviderStore(open_provider(local, agents_root, scope_key=key))
            return local

        def folder_store(self) -> Any:
            target = Path(self.folder).expanduser()
            if not target.is_absolute() and not target.exists():
                if hasattr(self, "resolve_scope"):
                    cand = self.resolve_scope().agents_root / target
                    if cand.exists() or target.parts[0] in ("plans", "findings", "decisions"):
                        target = cand
                else:
                    cand = Path.cwd() / ".agents" / target
                    if cand.exists():
                        target = cand
            status_folders = None
            default_status = "active"
            if target.name == "findings" or (target / "active").is_dir() or (target / "processed").is_dir():
                status_folders = {"active": "active", "processed": "processed"}
            elif target.name == "plans" or (target / "ready").is_dir() or (target / "completed").is_dir():
                status_folders = {
                    "draft": "draft",
                    "ready": "ready",
                    "executing": "executing",
                    "on-hold": "on-hold",
                    "done": "completed",
                }
                default_status = "draft"
            return FolderStore(target, status_folders=status_folders, default_status=default_status)

    class Query(_Base):
        """SQL-like query over all records in a folder (`SELECT ... FROM records ...`)."""

        _parsername_ = "query"

        sql: str = ""
        "Optional full SQL SELECT query against table `records`."
        ("sql",)

        select: str = ""
        "Comma-separated columns to select (when no raw SQL is given)."
        ("--select", "-s")

        where: str = ""
        "SQL WHERE clause (e.g. \"status = 'active' AND severity = 'high'\")."
        ("--where", "-w")

        order_by: str = ""
        "SQL ORDER BY clause (e.g. \"created desc, name asc\")."
        ("--order",)

        group_by: str = ""
        "SQL GROUP BY clause."
        ("--group",)

        limit: int = 0
        "Maximum rows to return (0 = all)."
        ("--limit", "-n")

        fmt: str = "table"
        "Output format: table, json, tsv, md."
        ("--format", "-f")

        def __call__(self) -> int:
            store = self.store()
            cols, rows = store.query(
                sql=self.sql or None,
                select=self.select or None,
                where=self.where or None,
                order_by=self.order_by or None,
                group_by=self.group_by or None,
                limit=self.limit or None,
            )
            _out(format_query_result(cols, rows, self.fmt))
            return 0

    class Show(_Base):
        """Print one record (or a single section / JSON)."""

        _parsername_ = "show"

        name: str = ""
        "Record name."
        ("name",)

        section: str = ""
        "Print only `## <section>`."
        ("--section", "-s")

        body_only: bool = False
        "Print only the Markdown body after frontmatter."
        ("--body",)

        as_json: bool = False
        "Emit JSON."
        ("--json",)

        def __call__(self) -> int:
            rec = self.store().require(self.name)
            if self.as_json:
                _out(json.dumps(rec.as_dict(), indent=2, ensure_ascii=False) + "\n")
            elif self.section:
                _out(rec.section_text(self.section))
            elif self.body_only:
                _out(rec.body.rstrip("\n") + "\n" if rec.body else "")
            else:
                _out(rec.render())
            return 0

    class Add(_Base):
        """Create a new frontmatter-Markdown record."""

        _parsername_ = "add"

        name: str = ""
        "Record name (slug)."
        ("name",)

        status: str = ""
        "Initial status (default: store default)."
        ("--status",)

        attr: "list[str]" = []
        "Frontmatter attribute `KEY=VALUE` (repeatable)."
        ("--attr", "-a")

        body: str = ""
        "Body text (after frontmatter)."
        ("--body", "-b")

        body_file: Optional[Path] = None
        "Read body text from file."
        ("--body-file",)

        complex_dir: bool = False
        "Create as a directory record `<name>/README.md`."
        ("--complex",)

        def __call__(self) -> int:
            meta = _parse_kv(list(self.attr))
            for status in (self.status, meta.get("status")):
                if status:
                    _refuse_closing(Path(self.folder), status)
            text = self.body
            if self.body_file is not None:
                text = Path(self.body_file).expanduser().read_text(encoding="utf-8-sig")
            rec = self.store().add(
                self.name,
                meta=meta,
                body=text,
                status=self.status or None,
                complex_dir=self.complex_dir,
            )
            _out("%s\n" % rec.path)
            return 0

    class Set(_Base):
        """Update frontmatter attributes (`KEY=VALUE`) on a record."""

        _parsername_ = "set"

        name: str = ""
        "Record name."
        ("name",)

        attrs: "list[str]" = []
        "Attributes as `KEY=VALUE` (repeatable)."
        ("--attr", "-a")

        unset: "list[str]" = []
        "Attribute keys to remove."
        ("--unset", "-u")

        def __call__(self) -> int:
            updates = _parse_kv(list(self.attrs))
            if not updates and not self.unset:
                raise fail("pass --attr KEY=VALUE or --unset KEY")
            if updates.get("status"):
                _refuse_closing(Path(self.folder), updates["status"])
            rec = self.store().set_attrs(self.name, updates, unset=list(self.unset))
            _out("%s\n" % rec.path)
            return 0

    class Edit(_Base):
        """Edit the Markdown body or a section of a record."""

        _parsername_ = "edit"

        name: str = ""
        "Record name."
        ("name",)

        section: str = ""
        "Target `## <section>` heading."
        ("--section", "-s")

        append: Optional[str] = None
        "Append text to the body or target section."
        ("--append",)

        replace: "list[str]" = []
        "Replace `OLD=NEW` in the body or target section."
        ("--replace", "-r")

        body: Optional[str] = None
        "Replace the entire Markdown body."
        ("--body", "-b")

        body_file: Optional[Path] = None
        "Replace the Markdown body from a file."
        ("--body-file",)

        def __call__(self) -> int:
            body = self.body
            if self.body_file is not None:
                body = Path(self.body_file).expanduser().read_text(encoding="utf-8-sig")
            rep = None
            if self.replace:
                if len(self.replace) != 1 or "=" not in self.replace[0]:
                    raise fail("--replace takes one `OLD=NEW` pair")
                old, new = self.replace[0].split("=", 1)
                rep = (old, new)
            rec = self.store().edit_body(
                self.name,
                body=body,
                section=self.section or None,
                append=self.append,
                replace=rep,
            )
            _out("%s\n" % rec.path)
            return 0

    class Mv(CloseArgs, _Base):
        """Move a record to a new status/folder and update its frontmatter status.

        A closing status (done, processed, ...) needs --commit, --owner with --date, or --moved-to."""

        _parsername_ = "mv"

        name: str = ""
        "Record name."
        ("name",)

        status: str = ""
        "Target status."
        ("status",)

        message: str = ""
        "What was done, for a closing status."
        ("--message", "-m")

        force: bool = False
        "Close a plan with unchecked phases; needs --owner."
        ("--force",)

        def __call__(self) -> int:
            store = self.store()
            status = _status_word(self.status)
            kind = Path(self.folder).name
            if kind == "decisions" or status not in _closing.CLOSING:
                if self.force or self.evidence().given():
                    raise fail("--force and the evidence options go with a closing status")
                rec = store.move(self.name, status)
            else:
                local = self.folder_store()
                if kind == "plans" and isinstance(store, FolderStore) and status in ("done", "completed"):
                    rec = _plans().PlansStore(local.root).set_status(
                        self.name, "done", note=self.message, force=self.force, evidence=self.evidence())
                else:
                    rec = self._close(store, local, "processed" if kind == "findings" and status in
                                      ("done", "completed") else status)
            _out("%s -> %s\n" % (rec.name, rec.path))
            return 0

        def _close(self, store: Any, local: Any, status: str) -> Any:
            if self.force and not self.owner.strip():
                raise fail("--force needs --owner")
            rec = store.require(self.name)
            review = "records mv %s %s review" % (self.folder, rec.name)
            fields, summary = _closing.check_close(
                self.evidence(), name=rec.name, text="%s\n%s" % (rec.description, rec.body),
                records_root=local.root, review=review,
                self_path=rec.path if isinstance(store, FolderStore) else None)
            name = rec.name
            store.move(name, status)
            today = _rec.today_iso()
            stamp = {"processed": today} if status == "processed" else {"closed": today}
            store.set_attrs(name, dict(fields, **stamp))
            note = self.message.strip()
            text = "## Resolution (%s)\n\n%s%s" % (today, note + "\n\n" if note else "", summary)
            return store.edit_body(name, append=text)

    class Rm(_Base):
        """Remove a record file (or complex record directory with --force)."""

        _parsername_ = "rm"

        name: str = ""
        "Record name."
        ("name",)

        force: bool = False
        "Remove even if done/processed or directory contains extra files."
        ("--force", "-f")

        def __call__(self) -> int:
            path = self.store().remove(self.name, force=self.force)
            _out("removed %s\n" % path)
            return 0

    class Providers(_Base):
        """Show the resolved record provider (default: markdown)."""

        _parsername_ = "providers"

        scope_key: str = "records"
        "Config section key (records, plans, findings)."
        ("--scope",)

        def __call__(self) -> int:
            store = self.folder_store()
            agents_root = self.resolve_scope().agents_root if hasattr(self, "resolve_scope") else store.root.parent
            prov = open_provider(store, agents_root, scope_key=self.scope_key)
            _out(json.dumps(prov.capabilities(), indent=2) + "\n")
            return 0

    class Audit(Cmd):
        """Report closed records without real evidence, work left uncommitted and decisions without the owner's word.

        Read-only (but for --fetch); exit 1 when anything is found. A path with no record folders prints NO RECORDS
        and, with --strict, also exits 1."""

        _parsername_ = "audit"

        repos: "list[str]" = []
        "Project directories to audit (default: the current one)."
        ("repos",)

        since: str = ""
        "Look at records closed on or after this day, YYYY-MM-DD."
        ("--since",)

        fetch: bool = False
        "`git fetch origin` in each repository first."
        ("--fetch",)

        store: "list[str]" = []
        "REPO=DIR: the records of REPO are in DIR, a project or a store (repeatable)."
        ("--store",)

        strict: bool = False
        "Exit 1 when a path has no records to check."
        ("--strict",)

        def __call__(self) -> int:
            try:
                since = datetime.date.fromisoformat(self.since)
            except ValueError:
                raise fail("pass --since YYYY-MM-DD") from None
            audit = _load_sibling("_audit", "_audit.py")
            stores = {}
            for pair in self.store:
                if "=" not in pair:
                    raise fail("--store takes REPO=DIR, not %r" % pair)
                repo, target = pair.split("=", 1)
                stores[Path(repo)] = Path(target)
            problems = audit.audit([Path(r) for r in self.repos or ["."]], since, fetch=self.fetch, stores=stores)
            for problem in problems:
                _out(problem.line() + "\n")
            unchecked = sum(1 for p in problems if p.kind == "no-records")
            found = len(problems) - unchecked
            if found or not unchecked:
                _out("%d problem(s)\n" % found)
            return 1 if found or (self.strict and unchecked) else 0

    _subcommands_ = [Query, Show, Add, Set, Edit, Mv, Rm, Providers, Audit]


if __name__ == "__main__":
    raise SystemExit(_duho_main(Records))
