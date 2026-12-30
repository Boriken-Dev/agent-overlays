"""The `pre-tool` hook (hooks/guard.py): what it refuses and what it lets through."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import tools_env  # noqa: F401  (clears the session variables)

GUARD = Path(__file__).resolve().parents[1] / "hooks" / "guard.py"
sys.path.insert(0, str(GUARD.parent))

import guard  # noqa: E402

CWD = "C:/work/project"
SP = "D:/profile/AppData/Local/Temp/claude/s/abc/scratchpad"


def judge(tool, command, cwd=CWD):
    return guard.judge({"cwd": cwd, "tool": {"kind": "execute", "name": tool, "input": {"command": command}}})


def params(rows):
    return pytest.mark.parametrize("command", rows, ids=range(len(rows)))


# Python from standard input

@params([
    "python - <<EOF\nEOF",
    "sed -i x f\npython - <<'EOF' 2>/dev/null || true\nEOF",
    "cd2=1; python - <<EOF\nEOF",
    '"$AGENTS_PYTHON" -I -X utf8 -',
    "$AGENTS_PYTHON -I -X utf8 - <<EOF\nEOF",
    "${AGENTS_PYTHON} -Xutf8 -I -",
    "C:/Python314/python.exe -I -",
    "'C:\\Python314\\python.exe' -I -",
    "python3.14 -W ignore -",
    "py -3 -",
    "echo 'print(1)' | python",
    "cat x.py | python3 -I -X utf8",
    "python < script.py",
    "python <<< 'print(1)'",
    "python <<EOF\nprint(1)\nEOF",
    'python -c ""',
    "python -c ''",
    "x=$(python - <<EOF\nEOF\n)",
    "bash -c 'python - <<EOF'",
    "timeout 5 python -",
    "env X=1 nice python -",
    "summarize-run -- python -",
    "echo x | xargs python",
])
def test_python_stdin_refused_bash(command):
    assert "standard input" in judge("Bash", command)


@params([
    "& $env:AGENTS_PYTHON -I -X utf8 -",
    "'print(1)' | & $env:AGENTS_PYTHON -I -X utf8",
    "@'\nprint(1)\n'@ | python -",
    "@'\nprint(1)\n'@ | & \"$env:AGENTS_PYTHON\"",
    "Get-Content x.py | python",
    '& "C:\\Python314\\python.exe" -I -',
    'python -c ""',
    "$env:X=1; & $env:AGENTS_PYTHON -",
])
def test_python_stdin_refused_powershell(command):
    assert "standard input" in judge("PowerShell", command)


@params([
    "python script.py",
    '"$AGENTS_PYTHON" -I -X utf8 script.py',
    "python -m pytest",
    "python -X utf8 -m pytest -q",
    'python -c "print(1)"',
    "python -c 'print(\"-\")'",
    "cat data | python script.py",
    "python script.py - <<EOF\nEOF",
    "python -m json.tool < a.json",
    "python --version | head -1",
    "git commit -m 'never run python - again'",
    "git commit -m \"$(cat <<'EOF'\nfix: refuse `python -` (and it's \"quoted\")\nEOF\n)\"",
    "cat > s.sh <<'EOF'\npython - <<X\ncd a && rm $x\nEOF",
    "grep -n 'pkill\\|killall' notes.md",
    "ls # python - <<EOF",
])
def test_bash_allowed(command):
    assert judge("Bash", command) is None


@params(["x=$((1<<2))\npkill y", "((x<<=1))\npkill y"])
def test_a_shift_is_no_heredoc(command):
    assert judge("Bash", command)


@params([
    "& $env:AGENTS_PYTHON -I -X utf8 script.py",
    "python -c 'print(1)'",
    "@'\ngit commit; pkill x\n'@ | git commit -F -",
    "Write-Output 'python -'",
    "<# python - #> Get-Date",
])
def test_powershell_allowed(command):
    assert judge("PowerShell", command) is None


# Kills by name

@params([
    "pkill -f vite",
    "killall node",
    "taskkill /IM node.exe /F",
    "taskkill //F //IM node.exe",
    "kill $(pgrep -f server)",
    "kill -9 `pidof x`",
    "kill $(cat run/*.pid)",
    "kill $(cat server.pid)",
    "PID=$(cat s.pid); kill $PID",
    "read p < s.pid; kill \"$p\"",
    "pgrep x | xargs kill",
    "wsl -- bash -c 'pkill x'",
])
def test_kill_by_name_refused_bash(command):
    assert judge("Bash", command)


@params([
    "Stop-Process -Name node",
    "kill -Name node",
    "Get-Process node | Stop-Process -Force",
    "Get-Process | Where-Object Name -eq x | Stop-Process",
    "Get-Process node | ForEach-Object { Stop-Process -Id $_.Id }",
    "Stop-Process -Id (Get-Process node).Id",
    "Stop-Process -Id (Get-Content s.pid)",
    "$id = Get-Content s.pid; Stop-Process -Id $id",
    "taskkill /IM node.exe",
])
def test_kill_by_name_refused_powershell(command):
    assert judge("PowerShell", command)


@pytest.mark.parametrize("tool,command", [
    ("Bash", "kill 1234"),
    ("Bash", "server & pid=$!; kill $pid"),
    ("Bash", "kill -0 $(cat s.pid)"),
    ("Bash", "taskkill //PID 1234 //F"),
    ("PowerShell", "Stop-Process -Id 1234 -Force"),
    ("PowerShell", "taskkill /PID 1234"),
    ("PowerShell", "Get-Process -Id 12 | Stop-Process"),
    ("PowerShell", "$p = Start-Process x -PassThru -WindowStyle Hidden; Stop-Process -Id $p.Id"),
])
def test_kill_by_pid_allowed(tool, command):
    assert judge(tool, command) is None


# WSL

@pytest.mark.parametrize("tool,command", [
    ("Bash", "wsl --shutdown"),
    ("Bash", "wsl.exe -t Fedora"),
    ("PowerShell", "wsl --terminate Fedora"),
    ("PowerShell", "Optimize-VHD -Path x.vhdx -Mode Full"),
    ("PowerShell", "@'\nselect vdisk file=x\ncompact vdisk\n'@ | diskpart"),
    ("Bash", "diskpart /s compact.txt"),
])
def test_wsl_stop_refused(tool, command):
    assert "WSL" in judge(tool, command)


@params(["wsl -l -v", "wsl -d Fedora -- ls -t", "wsl -e sort -t , x", "echo 'wsl --shutdown'",
         "WSL_STOP=1 wsl --terminate Fedora", "WSL_STOP=1 wsl.exe --shutdown"])
def test_wsl_use_allowed(command):
    assert judge("Bash", command) is None


# Pattern deletes at the top of a shared scratch folder

@pytest.mark.parametrize("tool,command", [
    ("Bash", "rm -rf /c/work/project/.agents/scratch/*"),
    ("Bash", "rm -f .agents/scratch/*.log"),
    ("Bash", "rm " + SP + "/tmp*"),
    ("Bash", "rm -rf " + SP + "/*/out"),
    ("Bash", "ls .agents/scratch | xargs rm -rf"),
    ("Bash", "for f in .agents/scratch/*; do rm -rf \"$f\"; done"),
    ("Bash", "find .agents/scratch -name '*.log' -delete"),
    ("PowerShell", "Remove-Item .agents\\scratch\\* -Recurse"),
    ("PowerShell", "Remove-Item -Path '" + SP + "\\*.txt'"),
    ("PowerShell", "del .agents/scratch/*.log"),
    ("PowerShell", "Get-ChildItem .agents/scratch | Remove-Item"),
    ("PowerShell", "Remove-Item -Path .agents/scratch -Filter *.log"),
    ("PowerShell", "foreach ($f in Get-ChildItem .agents/scratch) { Remove-Item $f }"),
    ("PowerShell", "Set-Location .agents/scratch; Remove-Item *"),
])
def test_scratch_pattern_delete_refused(tool, command):
    assert "scratch" in judge(tool, command)


@pytest.mark.parametrize("tool,command", [
    ("Bash", "rm -rf " + SP + "/my-task"),
    ("Bash", "rm " + SP + "/my-task/*.log"),
    ("Bash", "rm -rf .agents/scratch/my-task"),
    ("Bash", "rm build/*.o"),
    ("Bash", "ls .agents/scratch/my-task | xargs rm"),
    ("PowerShell", "Remove-Item .agents/scratch/my-task/* -Recurse"),
])
def test_scratch_own_folder_allowed(tool, command):
    assert judge(tool, command) is None


# Forms that prompt

@params([
    "cd /x && ls",
    "cd /x; make",
    "cd /x\nmake",
    "(cd /x)",
    "echo $(cd /x && pwd)",
    'rm -rf "$DIR"/*',
    "rm $f",
    "rm -rf $(mktemp -d)",
    "rmdir ${D}",
])
def test_prompting_forms_refused(command):
    assert "ask the user" in judge("Bash", command)


@pytest.mark.parametrize("tool,command", [
    ("Bash", "cd /x"),
    ("Bash", "git -C /x status"),
    ("Bash", "rm '$literal'"),
    ("Bash", "wsl -- bash -c 'cd /x && make'"),
    ("PowerShell", "Get-ChildItem x | ForEach-Object { Remove-Item $_.FullName }"),
])
def test_non_prompting_allowed(tool, command):
    assert judge(tool, command) is None


# -c code the shell expands

@pytest.mark.parametrize("tool,command", [
    ("Bash", 'python -c "print(`date`)"'),
    ("Bash", 'python -c "print(\'$(date)\')"'),
    ("PowerShell", 'python -c "print(`"a`")"'),
    ("PowerShell", 'python -c "print(\'$(Get-Date)\')"'),
])
def test_inline_substitution_refused(tool, command):
    assert "double quotes" in judge(tool, command)


def test_inline_single_quotes_allowed():
    assert judge("Bash", "python -c 'print(\"`x` $(y)\")'") is None


# Start-Process

@params([
    "Start-Process python -ArgumentList 'a.py'",
    "Start-Process -FilePath cargo -ArgumentList build",
    "Start-Process $env:AGENTS_PYTHON a.py",
    "start cmd '/c x'",
    "Start-Process .\\run.cmd",
])
def test_start_process_window_refused(command):
    assert "window" in judge("PowerShell", command)


@params([
    "Start-Process python a.py -WindowStyle Hidden",
    "Start-Process -NoNewWindow -FilePath git -ArgumentList status",
    "Start-Process notepad x.txt",
    "Start-Process https://example.com",
])
def test_start_process_allowed(command):
    assert judge("PowerShell", command) is None


# Wait loops and ssh

@params([
    "until [ -s f ]; do sleep 15; done; cat f",
    "while pgrep -f x >/dev/null; do sleep 10; done",
])
def test_wait_loop_refused(command):
    assert "wait loop" in judge("Bash", command)


@params(["for i in 1 2 3; do echo $i; done", "sleep 5", "while read l; do echo $l; done < f"])
def test_loops_allowed(command):
    assert judge("Bash", command) is None


@params(["ssh -o ConnectTimeout=5 build@host df", "scp -q a root@host:/x"])
def test_ssh_without_batchmode_refused(command):
    assert "BatchMode" in judge("Bash", command)


@params(["ssh -o BatchMode=yes root@host df", "git commit -m 'ssh into the host'",
         "ssh -oBatchMode=yes h 'python3 - <<EOF'"])
def test_ssh_allowed(command):
    assert judge("Bash", command) is None


# Agent calls

# find from the root in Git Bash

@pytest.fixture
def git_bash(monkeypatch):
    monkeypatch.setattr(guard, "GIT_BASH", True)


@params(["find / -name x", "find / -path '*kit*/secret.rs' -not -path '/proc/*'", "timeout 60 find // -name x | head",
         "find -L /proc -name x", "find /proc/registry/HKEY_CURRENT_USER -name x", "find /c/work / -name x",
         "bash -c 'find / -name x'", "/usr/bin/find / -maxdepth 5 -name x"])
def test_find_from_the_root_warns_and_names_the_way_through(command, git_bash):
    reason = judge("Bash", command)
    assert "FIND_ROOT=1" in reason and "registry" in reason


@params(["FIND_ROOT=1 find / -name x", "env FIND_ROOT=1 find / -name x", "FIND_ROOT=1 timeout 60 find / -name x",
         "find / -path /proc -prune -o -name x -print", "find / -xdev -name x", "find / -maxdepth 2 -name x",
         "find . -name x", "find /c/work -name x", "find /c -name x", "find /etc -path '/proc' -name x",
         "wsl -d Fedora -- find / -name x", "ssh -o BatchMode=yes h 'find / -name x'", "echo 'find / -name x'"])
def test_find_allowed(command, git_bash):
    assert judge("Bash", command) is None


def test_find_from_the_root_is_no_concern_off_windows(monkeypatch):
    monkeypatch.setattr(guard, "GIT_BASH", False)
    assert judge("Bash", "find / -name x") is None


def agent(**tool_input):
    return guard.judge({"tool": {"kind": "other", "name": "Agent", "input": tool_input}})


def test_agent_without_model_refused():
    reason = agent(prompt="x", subagent_type="general-purpose")
    assert "MODELS.md" in reason and "fork" in reason
    assert agent(prompt="x")


def test_agent_with_model_or_fork_allowed():
    assert agent(prompt="x", model="sonnet") is None
    assert agent(prompt="x", subagent_type="fork") is None


def test_other_tools_allowed():
    assert guard.judge({"tool": {"kind": "edit", "name": "Write", "input": {"content": "pkill x"}}}) is None


def run(payload):
    return subprocess.run([sys.executable, "-I", str(GUARD), "pre-tool"], input=payload, capture_output=True,
                          timeout=60, check=True).stdout


def test_as_a_process():
    out = run(json.dumps({"tool": {"kind": "execute", "name": "Bash", "input": {"command": "pkill x"}}}).encode())
    assert json.loads(out)["decision"] == "deny"
    assert run(b"not json") == b""
    assert run(json.dumps({"tool": {"kind": "execute", "name": "Bash", "input": {"command": "ls"}}}).encode()) == b""


def imports(tool, kind, tool_input):
    """The modules the hook imports for this call, and what it prints."""
    payload = json.dumps({"tool": {"kind": kind, "name": tool, "input": tool_input}}).encode()
    done = subprocess.run([sys.executable, "-I", "-X", "importtime", str(GUARD), "pre-tool"], input=payload,
                          capture_output=True, timeout=60, check=True)
    return {line.rsplit("|", 1)[-1].strip() for line in done.stderr.decode().splitlines()}, done.stdout


def test_a_tool_it_does_not_judge_returns_at_once():
    modules, out = imports("Read", "read", {"file_path": "C:/w/pkill.txt"})
    # os.path is posixpath on POSIX and is loaded at start-up; json and shlex come only with the parser.
    assert out == b"" and not modules & {"json", "shlex"}
    modules, out = imports("Bash", "execute", {"command": "pkill x"})
    assert "json" in modules and json.loads(out)["decision"] == "deny"


@params(["'", '"', "$(", "<<", "cat <<EOF", "((((", "}}}}", "`", "a |", "\\", "@'", "<#", "& ", "${", "<(", "$'"])
def test_unfinished_input_does_not_crash(command):
    for tool in ("Bash", "PowerShell"):
        judge(tool, command)
