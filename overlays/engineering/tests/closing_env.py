"""A project with a git repository and an `origin` to push to, built in a test's temporary directory."""
import subprocess
from pathlib import Path


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def commit(repo, name, message=None):
    Path(repo, name).write_text(name + "\n", encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", message or "add " + name)
    return git(repo, "rev-parse", "HEAD")


def project(tmp_path, name="proj"):
    """`(repo, sha)`: a clone with `.agents/` ignored and one commit, pushed to its bare origin."""
    origin = tmp_path / (name + ".git")
    repo = tmp_path / name
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false"),
                       ("commit.gpgsign", "false")):
        git(repo, "config", key, value)
    git(repo, "remote", "add", "origin", str(origin))
    (repo / ".gitignore").write_text(".agents\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    sha = commit(repo, "first")
    git(repo, "push", "-q", "-u", "origin", "main")
    (repo / ".agents").mkdir()
    return repo, sha
