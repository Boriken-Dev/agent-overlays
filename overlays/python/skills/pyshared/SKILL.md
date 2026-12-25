---
name: pyshared
description: Keep a Python repository's copies of the overlay's shared test and CI files (`tests/hermetic.py`, `tests/mutation/`, `tools/floor_constraints.py`) equal to the overlay's, with `check`, `update` and `list`.
---

# pyshared

Use `pyshared` (`skills/pyshared/pyshared.py`) to adopt, check and update the files this overlay shares with Python repositories. They live under the overlay's `repo/` tree at the path they have in a repository; the provenance line near the top of each names the overlay and the commit it was copied at. A shared file is edited in the overlay, never in a copy. `kb/PYTHON.md` ("Shared test and CI files") says what each file is.

- `pyshared list`: the shared files.
- `pyshared check REPO`: exits 1 naming each shared file REPO holds that differs from the overlay's (the commit on the provenance line is ignored) or has no header.
- `pyshared update REPO [FILE ...]`: rewrites the files REPO holds, or the named ones, or every one with `--all`, stamped with the overlay checkout's HEAD (`--commit` names another). It writes LF bytes and nothing outside REPO.

## Running

```bash
$AGENTS_PYTHON -I $PYTHON_OVERLAY_ROOT/skills/pyshared/pyshared.py --help
```

When the overlay's `[scripts]` launcher is on `PATH`, invoke `pyshared` directly.
