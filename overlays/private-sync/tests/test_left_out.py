"""``link`` and ``sync`` say which files the store's ignore rules leave out, and which kept types an
older ignore file lacks; they never change that file."""
from _link import DENIED_NAMES, KEPT_NAMES, branch_ignore_lines, link_project, sync_agents
from storekit import Logger, git, put

#: Rules written before source files were kept.
OLDER = "\n".join(["*", "!*/", "!*.md", "!*.toml", "!*.json", "!*.yaml", "!*.yml", "!*.txt", "!*.cfg", "!*.py",
                   "!*.sh", "!*.ps1", "!*.png", "!*.svg", "!*.jpg", "!.gitignore", "!.gitattributes",
                   "!.gitkeep", "!.ignore", "!.dotagents-install.json", "scratch/", "tmp/",
                   "__pycache__/", ".*/", "*.local.*", "local.env"]) + "\n"


def lines_with_paths(log):
    return [line.strip() for line in log.lines if line.startswith("  ")]


def test_sync_lists_what_the_rules_leave_out_and_the_kept_types_they_lack(kit):
    put(kit.store, ".gitignore", OLDER)
    put(kit.store, "tools/app/src/main.rs")
    put(kit.store, "tools/app/Cargo.lock")
    put(kit.store, "tools/app/Cargo.toml")
    for only_counted in ("scratch/a.bin", "tools/tmp/b.bin", "tools/__pycache__/c.pyc", "tools/app/target/d.rlib",
                         "tools/node_modules/e.js", "env/pyvenv.cfg", "env/bin/f"):
        put(kit.store, only_counted)
    for secret in ("deploy.key", "tools/api-token.bin", "secrets/g.bin"):
        put(kit.store, secret)
    log = Logger()
    assert sync_agents(kit.store, message="sync", logger=log) == 0
    assert lines_with_paths(log) == ["tools/app/Cargo.lock", "tools/app/src/main.rs"]
    assert "leave out 2 path(s)" in log.text
    assert "3 with a name that looks like a secret" in log.text
    for name in ("deploy", "api-token", "secrets/", "a.bin", "e.js", "d.rlib"):
        assert name not in log.text
    assert "*.rs" in log.text and "*.lock" in log.text and "`!*.rs`" in log.text
    assert "*.md" not in log.text.replace("`!*.md`", ""), "a type the file keeps is not reported"
    assert (kit.store / ".gitignore").read_bytes() == OLDER.encode("utf-8")
    assert "tools/app/src/main.rs" not in git(kit.store, "ls-files")


def test_a_long_list_is_cut_after_ten_and_link_lists_too(kit):
    put(kit.store, ".gitignore", "\n".join(branch_ignore_lines()) + "\n")
    for number in range(13):
        put(kit.store, "data/%02d.sqlite" % number)
    log = Logger()
    link_project(kit.project, kit.agents, name="app", logger=log)
    assert "leave out 13 path(s)" in log.text
    assert lines_with_paths(log) == ["data/%02d.sqlite" % n for n in range(10)] + ["... and 3 more"]
    assert "does not keep" not in log.text, "the current rules lack nothing"


def test_a_store_folder_of_the_directory_layout_lists_its_own_files_only(kit, monkeypatch):
    monkeypatch.setenv("AGENTS_STORE_LAYOUT", "dir")
    put(kit.agents, ".gitignore", "\n".join(branch_ignore_lines()) + "\n")
    put(kit.agents, "projects/other/x.sqlite")
    put(kit.agents, "projects/lib/y.sqlite")
    put(kit.agents, "projects/lib/notes.md")
    project = kit.project.parent / "lib"
    project.mkdir()
    log = Logger()
    link_project(project, kit.agents, logger=log)
    assert lines_with_paths(log) == ["projects/lib/y.sqlite"]


def test_nothing_is_said_when_nothing_is_left_out(kit):
    log = Logger()
    link_project(kit.project, kit.agents, name="app", logger=log)
    assert "leave out" not in log.text and "left out" not in log.text


def test_source_files_are_kept_and_build_output_beside_them_is_not():
    for name in ("*.rs", "*.dart", "*.ts", "*.js", "*.c", "*.h", "*.go", "*.lock", "*.patch"):
        assert name in KEPT_NAMES
    assert "target/" in DENIED_NAMES and "node_modules/" in DENIED_NAMES
