"""The command-line options that carry a close's evidence (see `_closing`)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from duho import Cmd

import _closing


class CloseArgs(Cmd):
    commit: "list[str]" = []
    "A commit the work is in, on origin's default branch (repeatable)."
    ("--commit",)

    owner: str = ""
    "The owner's words that close it, verbatim (needs --date)."
    ("--owner",)

    date: str = ""
    "The day the owner said it, YYYY-MM-DD."
    ("--date",)

    moved_to: str = ""
    "The record the work moved to: a path, or repo:name."
    ("--moved-to",)

    verified: str = ""
    "Where it was run, for a record that names a platform, a device or a live service."
    ("--verified",)

    offline: bool = False
    "Check --commit against the refs already fetched, without `git fetch`."
    ("--offline",)

    repo: Optional[Path] = None
    "The repository --commit is in (default: the project of the records)."
    ("--repo",)

    def evidence(self) -> "_closing.Evidence":
        return _closing.Evidence(
            commits=list(self.commit), owner=self.owner, date=self.date, moved_to=self.moved_to,
            verified=self.verified, offline=self.offline, repo=self.repo)
