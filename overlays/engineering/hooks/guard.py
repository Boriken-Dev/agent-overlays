#!/usr/bin/env python3
"""`pre-tool` hook: refuses tool calls that hang, flood a disk, stop other work or prompt the user.

Reads the hook payload (one JSON object) on standard input and answers
``{"decision": "deny", "reason": ...}`` or nothing. A shell command is split into its words, so a
refused form quoted inside a message or a heredoc body is not mistaken for a command.
Standard library only, Python 3.9+.
"""
from __future__ import annotations

import sys


def read_call():
    """The payload on standard input of a call this guard judges; exits at once for any other,
    since a harness may ask it about every tool."""
    raw = sys.stdin.buffer.read()
    if b'"execute"' not in raw and b'"Agent"' not in raw and b'"Task"' not in raw:
        sys.exit(0)
    return raw


if __name__ == "__main__":
    PAYLOAD = read_call()

import json
import posixpath
import re

MAX_DEPTH = 4


# --------------------------------------------------------------------------- #
# Lexer
# --------------------------------------------------------------------------- #


class Word:
    def __init__(self):
        self.text = ""          # quotes removed, expansions left as written
        self.raw = ""           # exactly as written
        self.expands = False    # holds a $ or backtick the shell expands
        self.subs = []          # the text of each command substitution in it


class Command:
    def __init__(self, depth, statement, piped, pipeline):
        self.words = []
        self.redirects = []     # "<", "<<" or "<<<"
        self.inputs = []        # the file of a "<"
        self.piped = piped      # standard input is a pipe
        self.pipeline = pipeline
        self.statement = statement
        self.depth = depth      # inside a subshell, block or substitution
        self.nested = False     # inside a string given to another shell
        self.body = ""          # heredoc text


class Lexer:
    """Splits ``source`` into commands, for Bash or PowerShell (``ps``)."""

    def __init__(self, source, ps):
        self.s = source
        self.ps = ps
        self.i = 0
        self.commands = []
        self.statement = 0
        self.pipeline = 0
        self.heredocs = []      # (delimiter, strip_tabs, command)

    def run(self):
        self._list(0, None)
        return self.commands

    def _peek(self, offset=0):
        at = self.i + offset
        return self.s[at] if at < len(self.s) else ""

    def _list(self, depth, closer):
        """Commands up to ``closer`` (``)``, ``}``, a backtick or the end)."""
        current = None
        piped = False

        def command():
            nonlocal current
            if current is None:
                current = Command(depth, self.statement, piped, self.pipeline)
                self.commands.append(current)
            return current

        def end(new_pipeline=True, new_statement=True):
            nonlocal current, piped
            current = None
            piped = False
            if new_pipeline:
                self.pipeline += 1
            if new_statement and depth == 0:
                self.statement += 1

        s, n = self.s, len(self.s)
        escape = "`" if self.ps else "\\"
        while self.i < n:
            c = s[self.i]
            if c == closer:
                self.i += 1
                return
            if c in " \t\r":
                self.i += 1
            elif c == escape and self._peek(1) == "\n":
                self.i += 2
            elif c == "\n":
                self.i += 1
                self._heredoc_bodies()
                # A line ending in a pipe or && goes on.
                if current is not None:
                    end()
            elif self.ps and c == "<" and self._peek(1) == "#":
                close = s.find("#>", self.i + 2)
                self.i = n if close < 0 else close + 2
            elif c == "#":
                close = s.find("\n", self.i)
                self.i = n if close < 0 else close
            elif c == ";":
                self.i += 1
                end()
            elif c == "|":
                if self._peek(1) == "|":
                    self.i += 2
                    end()
                else:
                    self.i += 2 if self._peek(1) == "&" else 1
                    end(new_pipeline=False, new_statement=False)
                    piped = True
            elif c == "&":
                if self._peek(1) == "&":
                    self.i += 2
                    end()
                elif self._peek(1) == ">":
                    self.i += 2
                    self._redirect_target(command())
                elif self.ps and current is None:
                    self.i += 1  # the call operator
                else:
                    self.i += 1
                    end()
            elif c in "<>":
                self._redirect(command())
            elif not self.ps and s.startswith("((", self.i):
                self.i = self._arithmetic_end(self.i)
            elif c.isdigit() and self._peek(1) in ("<", ">"):
                self.i += 1
            elif c == "(" or (c == "{" and (self.ps or self._peek(1) in " \t\n")):
                self.i += 1
                if self.ps and current is not None:
                    # An argument in parentheses, or a script block.
                    start = self.i
                    host = current
                    self._list(depth + 1, ")" if c == "(" else "}")
                    word = Word()
                    word.raw = s[start - 1:self.i]
                    word.text = word.raw
                    word.expands = True
                    if c == "(":
                        word.subs.append(s[start:self.i - 1])
                    host.words.append(word)
                else:
                    self._list(depth + 1, ")" if c == "(" else "}")
                    end(new_pipeline=False, new_statement=False)
            elif c in ")}":
                self.i += 1
                end(new_pipeline=False, new_statement=False)
            else:
                target = command()
                target.words.append(self._word(depth, closer))

    def _arithmetic_end(self, at):
        """Past the ``))`` of the ``((`` at ``at``: a ``<<`` in there is a shift, not a heredoc."""
        level = 0
        while at < len(self.s):
            level += {"(": 1, ")": -1}.get(self.s[at], 0)
            at += 1
            if level == 0:
                break
        return at

    def _redirect(self, command):
        s = self.s
        if s.startswith("<<<", self.i):
            self.i += 3
            command.redirects.append("<<<")
            self._redirect_target(command)
        elif not self.ps and s.startswith("<<", self.i):
            self.i += 2
            strip = self._peek() == "-"
            if strip:
                self.i += 1
            while self._peek() in (" ", "\t"):
                self.i += 1
            word = self._word(command.depth, None)
            command.redirects.append("<<")
            self.heredocs.append((word.text, strip, command))
        elif self._peek() == "<":
            self.i += 1
            if self._peek() == "(":
                self.i += 1
                self._list(command.depth + 1, ")")
                command.inputs.append("")
            else:
                command.inputs.append(self._redirect_target(command).text)
            command.redirects.append("<")
        else:
            self.i += 1
            if self._peek() == ">":
                self.i += 1
            if self._peek() == "&":
                self.i += 1
            self._redirect_target(command)

    def _redirect_target(self, command):
        while self._peek() in (" ", "\t"):
            self.i += 1
        if self._peek() in ("", "\n", ";", "|", "&", ")", "<", ">"):
            return Word()
        return self._word(command.depth, None)

    def _heredoc_bodies(self):
        for delimiter, strip, command in self.heredocs:
            lines = []
            while self.i < len(self.s):
                close = self.s.find("\n", self.i)
                close = len(self.s) if close < 0 else close
                line = self.s[self.i:close]
                self.i = close + 1
                if (line.lstrip("\t") if strip else line).rstrip("\r") == delimiter:
                    break
                lines.append(line)
            command.body = "\n".join(lines)
        self.heredocs = []

    def _word(self, depth, closer):
        word = Word()
        s, n = self.s, len(self.s)
        start = self.i
        parts = []
        if self.ps and s.startswith(("@'", '@"'), self.i):
            quote = s[self.i + 1]
            close = s.find("\n" + quote + "@", self.i + 2)
            close = n if close < 0 else close
            word.text = s[self.i + 2:close].strip("\r\n")
            word.expands = quote == '"' and "$" in word.text
            self.i = min(n, close + 3)
            word.raw = s[start:self.i]
            return word
        while self.i < n:
            c = s[self.i]
            if c in " \t\r\n;|&<>()" or c == closer:
                break
            if c == "'":
                close = s.find("'", self.i + 1)
                close = n if close < 0 else close
                parts.append(s[self.i + 1:close])
                self.i = close + 1
                if self.ps and self._peek() == "'":
                    parts.append("'")
            elif c == '"':
                self.i += 1
                self._double(word, parts, depth)
            elif not self.ps and s.startswith("$((", self.i):
                end = self._arithmetic_end(self.i + 1)
                parts.append(s[self.i:end])
                word.expands = True
                self.i = end
            elif c == "$" and self._peek(1) == "(":
                self._substitution(word, parts, depth, 2, ")")
            elif c == "$" and self._peek(1) == "{":
                close = s.find("}", self.i)
                close = n - 1 if close < 0 else close
                parts.append(s[self.i:close + 1])
                word.expands = True
                self.i = close + 1
            elif c == "$" and not self.ps and self._peek(1) == "'":
                self.i += 1
            elif c == "`" and not self.ps:
                self._substitution(word, parts, depth, 1, "`")
            elif c == ("`" if self.ps else "\\"):
                if self._peek(1) != "\n":
                    parts.append(self._peek(1))
                self.i += 2
            elif c == "{" and self.ps:
                break
            elif c == "}" and self.ps:
                break
            else:
                if c == "$":
                    word.expands = True
                parts.append(c)
                self.i += 1
        if self.i == start and self.i < n:  # never stand still
            parts.append(s[self.i])
            self.i += 1
        word.text = "".join(parts)
        word.raw = s[start:self.i]
        return word

    def _double(self, word, parts, depth):
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c == '"':
                self.i += 1
                if self.ps and self._peek() == '"':
                    parts.append('"')
                    self.i += 1
                    continue
                return
            if c == "$" and self._peek(1) == "(":
                self._substitution(word, parts, depth, 2, ")")
            elif c == "`" and not self.ps:
                self._substitution(word, parts, depth, 1, "`")
            elif c == ("`" if self.ps else "\\"):
                following = self._peek(1)
                if not self.ps and following not in '$`"\\\n':
                    parts.append(c)
                parts.append(following)
                self.i += 2
            else:
                if c == "$":
                    word.expands = True
                parts.append(c)
                self.i += 1

    def _substitution(self, word, parts, depth, width, closer):
        start = self.i
        self.i += width
        saved, self.heredocs = self.heredocs, []
        pipeline = self.pipeline
        self.pipeline += 1
        self._list(depth + 1, closer)
        self.pipeline = max(self.pipeline + 1, pipeline)
        self.heredocs = saved
        word.expands = True
        word.subs.append(self.s[start + width:self.i - 1])
        parts.append(self.s[start:self.i])


# --------------------------------------------------------------------------- #
# What a command runs
# --------------------------------------------------------------------------- #

_ASSIGN = re.compile(r"^[A-Za-z_]\w*\+?=")
_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "time", "!", "{", "&", "."}
# wrapper name -> options of it that take a value
_WRAPPERS = {
    "env": {"-u", "-C"}, "timeout": {"-s", "-k"}, "nice": {"-n"}, "nohup": set(), "sudo": {"-u", "-g"},
    "exec": set(), "command": set(), "stdbuf": set(), "setsid": set(), "winpty": set(),
    "xargs": {"-I", "-n", "-P", "-d", "-L", "-E", "-a", "-s"},
}
_RUNNERS = {"summarize-run", "build-slot", "pyvenv", "uv", "poetry"}


def base_name(text):
    name = re.split(r"[\\/]", text)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def program(command):
    """``(name, argument words, wrappers passed)`` of a command."""
    words = command.words
    i, wrappers = 0, []
    while i < len(words):
        text = words[i].text
        name = base_name(text)
        if _ASSIGN.match(text) or text in _KEYWORDS:
            i += 1
        elif name in _WRAPPERS:
            wrappers.append(name)
            takes = _WRAPPERS[name]
            i += 1
            while i < len(words) and (words[i].text.startswith("-") or _ASSIGN.match(words[i].text)):
                i += 2 if words[i].text in takes else 1
            if name == "timeout":
                i += 1
        elif name in _RUNNERS:
            rest = [w.text for w in words[i + 1:]]
            if "--" in rest:
                i += rest.index("--") + 2
            elif name in ("uv", "poetry") and rest[:1] == ["run"]:
                i += 2
            else:
                break
            wrappers.append(name)
        else:
            break
    if i >= len(words):
        return "", [], wrappers
    return words[i].text, words[i + 1:], wrappers


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #


class Refused(Exception):
    pass


_PYTHON = re.compile(r"^(?:py|pyw|python|pythonw|python\d+(?:\.\d+)?t?)$")
_PYTHON_VAR = re.compile(r"^\$(?:\{?AGENTS_PYTHON\}?|\{?env:AGENTS_PYTHON\}?)$", re.IGNORECASE)

SCRIPT_FILE = 'Write the script to a file and run it: "$AGENTS_PYTHON" -I path/to/script.py.'


def is_python(name):
    return bool(_PYTHON_VAR.match(name) or _PYTHON.match(base_name(name)))


def check_python(command, args):
    texts = [w.text for w in args]
    i, code, operand = 0, None, None
    while i < len(args):
        text = texts[i]
        if text == "--":
            i += 1
            operand = texts[i] if i < len(args) else None
            break
        if text == "-" or not text.startswith("-") or len(text) < 2:
            operand = text
            break
        if text in ("--version", "--help", "-V", "-VV", "-h", "-?", "--list", "-0", "-0p"):
            return
        if text == "--check-hash-based-pycs":
            i += 2
            continue
        if text.startswith("--") or re.match(r"^-(\d|V:)", text):
            i += 1
            continue
        step = 1
        for at, flag in enumerate(text[1:], 1):
            attached = text[at + 1:]
            if flag == "m":
                return
            if flag == "c":
                if attached:
                    code = args[i]
                    value = attached
                elif i + 1 < len(args):
                    code = args[i + 1]
                    value = code.text
                else:
                    return
                check_inline(code, value)
                return
            if flag in "XW":
                step = 1 if attached else 2
                break
        i += step
    if operand == "-":
        raise Refused("Python reading its script from standard input ('-') can loop as a REPL and fill the "
                      "disk. " + SCRIPT_FILE)
    if operand is None and (command.piped or command.redirects):
        raise Refused("Python with no script, fed by a pipe, heredoc or redirect, reads its script from "
                      "standard input. " + SCRIPT_FILE)


def check_inline(word, value):
    if not value:
        raise Refused("an empty -c leaves Python reading standard input. " + SCRIPT_FILE)
    raw = word.raw[word.raw.find('"'):] if '"' in word.raw else ""
    single = word.raw.find("'")
    if raw and (single < 0 or single > word.raw.find('"')) and ("`" in raw or "$(" in raw):
        raise Refused("Python -c code in double quotes holds a backtick or $(, which the shell runs before "
                      "Python sees it. Use single quotes, or write the code to a file and run it.")


_BY_PID = "Stop by PID, and only a process you started: kill 1234 / Stop-Process -Id 1234 / taskkill /PID 1234."
_FINDERS = re.compile(r"(?:^|[\s(|;&])(?:pgrep|pidof|cat|head|tail|awk|grep|ps|gps|Get-Process|Get-Content|gc|"
                      r"Get-CimInstance|findstr|Select-String)(?=[\s)|;&]|$)|^\s*<", re.IGNORECASE)


def check_kill(command, name, args, wrappers, context):
    low = base_name(name)
    texts = [w.text for w in args]
    if low in ("pkill", "killall"):
        raise Refused("%s kills every process whose name matches, other sessions' included. %s" % (low, _BY_PID))
    if low == "taskkill" and any(re.match(r"^(?://|/|-)im$", t, re.IGNORECASE) for t in texts):
        raise Refused("taskkill /IM kills by image name. " + _BY_PID)
    stop = low in ("stop-process", "spps") or (low == "kill" and context.ps)
    if stop and any(re.match(r"^-(?:n\w*|processn\w*)(?::.*)?$", t, re.IGNORECASE) for t in texts):
        raise Refused("Stop-Process -Name kills by name. " + _BY_PID)
    takes_input = command.piped or (command.depth and any("$_" in t or "$PSItem" in t for t in texts))
    if stop and takes_input and command.statement in context.named_queries:
        raise Refused("Get-Process piped into Stop-Process kills by name. " + _BY_PID)
    if not (stop or low == "kill"):
        return
    if low == "kill" and any(t in ("-0", "-l", "-L") for t in texts):
        return
    if "xargs" in wrappers:
        raise Refused("xargs kill takes process ids from a search. " + _BY_PID)
    for word in args:
        if any(_FINDERS.search(sub) for sub in word.subs):
            raise Refused("the process ids come from a search by name or from a pid file, which may be stale. "
                          + _BY_PID)
        for variable in re.findall(r"\$\{?(\w+)", word.text):
            if variable.lower() in context.searched:
                raise Refused("$%s was read from a process search or a pid file, which may be stale. %s"
                              % (variable, _BY_PID))


def check_wsl(command, name, args, context):
    low = base_name(name)
    stopping = "It stops the WSL machine other sessions are using. Leave WSL running."
    texts = [w.text.lower() for w in args]
    if low == "wsl":
        for text in texts:
            if text in ("--", "-e", "--exec"):
                break
            if text in ("--shutdown", "--terminate", "-t"):
                if any(w.text == "WSL_STOP=1" for w in command.words):
                    return
                raise Refused("wsl %s is refused. %s When it must stop (it no longer answers, or its disk is to be "
                              "compacted), tell the other sessions first, then put WSL_STOP=1 in front, in Bash."
                              % (text, stopping))
    if low == "optimize-vhd":
        raise Refused("Optimize-VHD compacts a virtual disk. " + stopping)
    if low == "diskpart" and "compact" in context.source.lower():
        raise Refused("diskpart compact compacts a virtual disk. " + stopping)


_GLOB = re.compile(r"[*?\[]")
_VARIABLE = re.compile(r"\$\{?(?:env:)?(\w+)\}?")
_SCRATCH = re.compile(r"(?:^|/)\.agents/scratch$|(?:appdata/local/temp|^/tmp)/claude[^/]*/(?:.*/)?scratchpad$",
                      re.IGNORECASE)
_DELETERS = {"rm", "rmdir", "unlink"}
_PS_DELETERS = {"remove-item", "ri", "del", "erase", "rd", "rmdir", "rm"}
_LISTERS = {"ls", "dir", "find", "get-childitem", "gci", "echo", "printf"}
_SCRATCH_SAFE = "Delete by a literal path inside your own scratch folder, such as scratch/<task>/."


def normalize(path, cwd, variables):
    path = path.replace("\\", "/")

    def value(match):
        key = match.group(1).lower()
        if key in variables:
            return variables[key]
        if key in ("home", "userprofile"):
            return "/home"
        if key in ("temp", "tmp"):
            return "/home/AppData/Local/Temp"
        if key == "pwd":
            return cwd
        return match.group(0)

    path = _VARIABLE.sub(value, path)
    if path.startswith("~"):
        path = "/home" + path[1:]
    path = re.sub(r"^/(?:mnt/)?([A-Za-z])/", r"\1:/", path)
    if not (path.startswith("/") or re.match(r"^[A-Za-z]:", path) or path.startswith("$")):
        path = posixpath.join(cwd or ".", path)
    return posixpath.normpath(path)


def at_scratch_top(path, cwd, variables):
    """Whether a pattern (a glob or an unresolved variable) matches entries directly in a shared
    scratch folder."""
    parts = normalize(path, cwd, variables).split("/")
    for index, part in enumerate(parts):
        if _GLOB.search(part) or "$" in part:
            return bool(_SCRATCH.search("/".join(parts[:index]) or "."))
    return False


def operands(args, ps):
    found = []
    skip = False
    for word in args:
        text = word.text
        if skip:
            skip = False
        elif ps and re.match(r"^-(?:path|literalpath)$", text, re.IGNORECASE):
            continue
        elif ps and re.match(r"^-(?:filter|include|exclude|erroraction|ea|depth)$", text, re.IGNORECASE):
            skip = True
        elif text.startswith("-"):
            continue
        else:
            found.extend(part for part in (text.split(",") if ps else [text]) if part)
    return found


def check_scratch_delete(command, name, args, wrappers, context):
    low = base_name(name)
    deleters = _PS_DELETERS if context.ps else _DELETERS
    deny = "deleting by pattern at the top of a shared scratch folder removes other agents' files. " + _SCRATCH_SAFE
    cwd, variables = context.cwd, context.variables
    if low == "find":
        texts = [w.text for w in args]
        if "-delete" in texts or any(base_name(t) in deleters for t in texts):
            roots = []
            for text in texts:
                if text.startswith("-") or text in ("(", "!"):
                    break
                roots.append(text)
            if any(_SCRATCH.search(normalize(root, cwd, variables)) for root in roots or ["."]):
                raise Refused(deny)
        return
    if low not in deleters:
        return
    targets = operands(args, context.ps)
    for target in targets:
        if at_scratch_top(target, cwd, variables):
            raise Refused(deny)
        for variable in _VARIABLE.findall(target):
            for item in context.loops.get(variable.lower(), []):
                if at_scratch_top(item, cwd, variables) or _SCRATCH.search(normalize(item, cwd, variables)):
                    raise Refused(deny)
    fed = "xargs" in wrappers or (command.piped and not targets)
    if context.ps and any(re.match(r"^-(?:filter|include)$", w.text, re.IGNORECASE) for w in args):
        if any(_SCRATCH.search(normalize(t, cwd, variables)) for t in targets or ["."]):
            raise Refused(deny)
    if not fed:
        return
    for other in context.commands:
        if other.pipeline != command.pipeline or other is command:
            continue
        lister, listed, _ = program(other)
        if base_name(lister) not in _LISTERS:
            continue
        for target in operands(listed, context.ps)[:1] or ["."]:
            if at_scratch_top(target, cwd, variables) or _SCRATCH.search(normalize(target, cwd, variables)):
                raise Refused(deny)


_CD = {"cd", "chdir", "pushd", "set-location", "sl", "push-location"}


def check_prompting(command, name, args, context):
    if command.nested:
        return
    low = base_name(name)
    if low in _CD and (command.depth or len([c for c in context.commands if not c.nested]) > 1):
        raise Refused("a cd inside a compound command makes the harness ask the user. Name the folder in the "
                      "command instead (git -C DIR, --manifest-path, absolute paths), or run a script file "
                      "that changes folder.")
    removes = not context.ps and low in ("rm", "rmdir")
    if context.ps and low in _PS_DELETERS:
        removes = any(re.match(r"^-r(?:e|ec|ecu|ecur|ecurs|ecurse|f)?$", w.text, re.IGNORECASE) for w in args)
    if removes and any(w.expands and not w.text.startswith("-") for w in args):
        raise Refused("removing a path built from $VAR or $(...) makes the harness ask the user (it could be "
                      "empty). Spell the path out, or delete from a script file that checks it.")


_CONSOLE = {"python", "py", "pwsh", "powershell", "cmd", "bash", "sh", "git", "ssh", "cargo", "rustc", "node",
            "npm", "npx", "dotnet", "java", "uv", "uvicorn", "flutter", "dart", "wsl", "ollama", "llama-server",
            "llama-cli", "make", "cmake", "ninja", "claude", "codex", "dotagents", "ping", "adb"}


def check_start_process(command, name, args, context):
    if not context.ps or base_name(name) not in ("start-process", "saps", "start"):
        return
    file_path = None
    skip_value = re.compile(r"^-(?:arg\w*|working\w*|wd|redirect\w*|verb|credential|environment)$", re.IGNORECASE)
    i = 0
    while i < len(args):
        text = args[i].text
        if re.match(r"^-(?:nonew\w*|nnw)(?::.*)?$", text, re.IGNORECASE):
            return
        if re.match(r"^-(?:w|wi\w*)$", text, re.IGNORECASE):
            if i + 1 < len(args) and args[i + 1].text.lower() == "hidden":
                return
            i += 2
            continue
        if re.match(r"^-filepath$", text, re.IGNORECASE):
            if i + 1 < len(args):
                file_path = args[i + 1].text
            i += 2
            continue
        if skip_value.match(text):
            i += 2
            continue
        if not text.startswith("-") and file_path is None:
            file_path = text
        i += 1
    if file_path is None:
        return
    base = base_name(file_path)
    if (_PYTHON_VAR.match(file_path) or base in _CONSOLE or re.match(r"^python\d", base)
            or base.endswith((".bat", ".cmd", ".ps1"))):
        raise Refused("Start-Process of a console program leaves a terminal window open. Add -WindowStyle Hidden "
                      "or -NoNewWindow.")


def check_remote(name, args):
    low = base_name(name)
    if low in ("ssh", "scp", "sftp") and not re.search(r"BatchMode[= ]+yes", " ".join(w.text for w in args),
                                                       re.IGNORECASE):
        raise Refused("%s without -o BatchMode=yes waits forever on a password prompt. Add -o BatchMode=yes "
                      "(and -o ConnectTimeout=N)." % low)


GIT_BASH = sys.platform in ("win32", "cygwin", "msys")
_REGISTRY = re.compile(r"^/+(?:proc(?:/registry[^/]*(?:/.*)?)?)?$")


def check_find_root(command, name, args, context):
    """Git Bash shows the Windows registry as files below /proc/registry, and `find` keeps a handle for
    each key it walks until it ends: millions of them, and gigabytes of kernel memory."""
    if not GIT_BASH or context.ps or context.linux or base_name(name) != "find":
        return
    if any(w.text == "FIND_ROOT=1" for w in command.words):
        return
    texts = [w.text for w in args]
    while texts and texts[0] in ("-H", "-L", "-P"):
        texts.pop(0)
    roots = []
    for text in texts:
        if text.startswith("-") or text in ("(", "!"):
            break
        roots.append(posixpath.normpath(text))
    walked = [root for root in roots if _REGISTRY.match(root)]
    if not walked or "-xdev" in texts or "-mount" in texts:
        return
    if "-prune" in texts and any(t.startswith("/proc") for t in texts[len(roots):]):
        return
    depth = texts[texts.index("-maxdepth") + 1:][:1] if "-maxdepth" in texts else []
    if depth and depth[0].isdigit() and int(depth[0]) <= 2:
        return
    raise Refused("in Git Bash, find %s also walks the Windows registry (/proc/registry) and keeps a handle for "
                  "every key, which fills the machine's memory; -not -path does not stop it. Name a folder, or use "
                  "git ls-files or a file-search tool; for a whole drive, find /c. If it must start there, skip "
                  "that folder: find / -path /proc -prune -o -name NAME -print. To run it as it is, put "
                  "FIND_ROOT=1 in front, and see that it ends." % walked[0])


def inner_shell(name, args, ps):
    """``(script, is PowerShell)`` when the command hands a string or words to another shell here."""
    low = base_name(name)
    texts = [w.text for w in args]
    if low in ("bash", "sh", "zsh", "dash"):
        for i, text in enumerate(texts[:-1]):
            if re.match(r"^-[a-z]*c[a-z]*$", text):
                return texts[i + 1], False
    elif low in ("pwsh", "powershell"):
        for i, text in enumerate(texts):
            if re.match(r"^-(?:c|com\w*)$", text, re.IGNORECASE):
                return " ".join(texts[i + 1:]), True
    elif low == "wsl":
        for i, text in enumerate(texts):
            if text in ("--", "-e", "--exec"):
                return " ".join(w.raw for w in args[i + 1:]), False
    elif low == "eval":
        return " ".join(texts), ps
    return None


class Context:
    def __init__(self, source, ps, cwd, linux=False):
        self.source = source
        self.ps = ps
        self.linux = linux      # a command handed to WSL
        self.cwd = cwd
        self.commands = Lexer(source, ps).run()
        self.variables = {}     # name -> literal value assigned in this command
        self.loops = {}         # loop variable -> the words it walks
        self.searched = set()   # names assigned from a process search or a pid file
        self.named_queries = set()
        for command in self.commands:
            self._learn(command)

    def _learn(self, command):
        words = command.words
        if not words:
            return
        name, args, _ = program(command)
        texts = [w.text for w in words]
        low = base_name(name)
        if low in ("get-process", "gps") and not any(t.lower() == "-id" for t in texts):
            self.named_queries.add(command.statement)
        if low == "read" and (command.redirects or command.piped):
            self.searched.update(w.text.lower() for w in args if not w.text.startswith("-"))
        for word in words:
            match = re.match(r"^([A-Za-z_]\w*)=(.*)$", word.text, re.DOTALL)
            if match:
                self._assign(match.group(1), match.group(2), word.subs)
        if self.ps and len(words) > 2 and texts[0].startswith("$") and texts[1] == "=":
            key = texts[0].lstrip("$")
            rest = " ".join(texts[2:])
            subs = [s for w in words[2:] for s in w.subs]
            if _FINDERS.search(rest):
                subs.append(rest)
            self._assign(key, texts[2] if len(words) == 3 else "", subs)
        if len(texts) > 2 and texts[0] == "for" and texts[2] == "in":
            self.loops[texts[1].lower()] = texts[3:]
        if texts[0].lower() == "foreach" and len(words) > 1:
            match = re.match(r"^\(\s*\$(\w+)\s+in\s+(.*)\)$", words[1].raw, re.DOTALL)
            if match:
                self.loops[match.group(1).lower()] = [
                    t.strip("'\"") for t in match.group(2).split() if not t.startswith("-")]

    def _assign(self, name, value, subs):
        key = name.lower()
        if any(_FINDERS.search(s) for s in subs):
            self.searched.add(key)
        elif value and "$" not in value and "`" not in value:
            self.variables[key] = value


def check_shell(source, ps, cwd, nested=False, depth=0, linux=False):
    """Raise :class:`Refused` for a shell command that breaks a rule."""
    context = Context(source, ps, cwd, linux)
    loops = False
    sleeps = False
    for command in context.commands:
        command.nested = nested
    for command in context.commands:
        if not command.words:
            continue
        name, args, wrappers = program(command)
        if not ps and command.words[0].text in ("while", "until"):
            loops = True
        low = base_name(name)
        sleeps = sleeps or low == "sleep"
        if is_python(name):
            check_python(command, args)
        check_kill(command, name, args, wrappers, context)
        check_wsl(command, name, args, context)
        check_scratch_delete(command, name, args, wrappers, context)
        check_start_process(command, name, args, context)
        check_remote(name, args)
        check_find_root(command, name, args, context)
        if low in _CD and args:
            context.cwd = normalize(args[-1].text, context.cwd, context.variables)
        if depth < MAX_DEPTH:
            inner = inner_shell(name, args, ps)
            if inner:
                check_shell(inner[0], inner[1], context.cwd, True, depth + 1, linux or low == "wsl")
            elif low in ("bash", "sh") and command.body:
                check_shell(command.body, False, context.cwd, True, depth + 1, linux)
    # Last, so a call that also harms other work is refused for that reason.
    for command in context.commands:
        if command.words:
            name, args, _ = program(command)
            check_prompting(command, name, args, context)
    if loops and sleeps:
        raise Refused("a shell wait loop (until/while ... sleep) outlives its caller and, with pgrep -f, matches "
                      "itself. Run the long command with run_in_background and wait for its completion notice, or "
                      "check once and report.")


def check_agent(tool_input):
    if tool_input.get("model") or tool_input.get("subagent_type") == "fork":
        return
    raise Refused("this Agent call names no model, so it would inherit the most expensive one. Set `model` by "
                  "the role table in the engineering overlay's kb/MODELS.md (implementation, tests and docs: "
                  '"sonnet"; plans and reviews: "opus"), or use subagent_type: "fork".')


def judge(payload):
    """The reason the call in ``payload`` is refused, or None."""
    tool = payload.get("tool") or {}
    name = tool.get("name") or ""
    tool_input = tool.get("input")
    if not isinstance(tool_input, dict):
        return None
    try:
        if name in ("Agent", "Task"):
            check_agent(tool_input)
            return None
        if tool.get("kind") != "execute":
            return None
        command = tool_input.get("command", tool_input.get("cmd"))
        if isinstance(command, list):
            words = [str(w) for w in command]
            if len(words) > 2 and base_name(words[0]) in ("bash", "sh", "zsh") and words[1].endswith("c"):
                command = words[2]
            else:
                command = " ".join("'%s'" % w.replace("'", "'\\''") for w in words)
        if not isinstance(command, str) or not command:
            return None
        check_shell(command, name.lower() == "powershell", str(payload.get("cwd") or "."))
    except Refused as refused:
        return "Refused: %s" % refused
    return None


def main():
    try:
        payload = json.loads(PAYLOAD.decode("utf-8"))
    except ValueError:
        return
    reason = judge(payload) if isinstance(payload, dict) else None
    if reason:
        sys.stdout.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")


if __name__ == "__main__":
    main()
