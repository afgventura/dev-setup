#!/usr/bin/env python3
"""PreToolUse hook (Bash, Monitor): a heavy search must have a time limit.

guard-wide-search.py counts files, so it does not see a slow search of one very
large file, and it does not look inside inline Python. Both can use a core for
hours. This guard blocks them unless `timeout <seconds>` (at most MAX_TIMEOUT)
starts the command. A search inside a script file is not seen by this hook.
Exit 2 = block, with the reason on stderr.
"""
import glob
import importlib.machinery
import importlib.util
import json
import os
import re
import sys

MB = 1024 * 1024
MAX_FILE = float(os.environ.get("CLAUDE_SEARCH_MAX_FILE_MB", "100")) * MB
MAX_FILE_REPEAT = float(os.environ.get("CLAUDE_SEARCH_MAX_FILE_REPEAT_MB", "10")) * MB
MAX_TIMEOUT = 120
TOOLS = {"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack"}
SKIP = {"sudo", "command", "time", "nice", "nohup", "env", "if", "then", "do", "else", "while", "until", "{", "!"}
REPEAT = re.compile(r"\{\d*,?(\d{2,})\}")
WALK = re.compile(r"recursive\s*=\s*True|\.rglob\(|\bos\.walk\(|\.glob\(\s*[rf]?['\"][^'\"]*\*\*")
PYTHON = re.compile(
    r"(?:^|[;&|(\n]|\$\()[ \t]*(?P<before>(?:[^\s;&|()]+[ \t]+)*?)(?:\S*/)?python[0-9.]*[ \t]+(?P<rest>[^\n]*)"
)

_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-wide-search.py")
_loader = importlib.machinery.SourceFileLoader("guard_wide_search_words", _path)
shared = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(shared)


def limited(words):
    """True when `timeout` with a short limit starts these words."""
    for i, w in enumerate(words):
        if w.rsplit("/", 1)[-1] != "timeout":
            continue
        for x in words[i + 1:]:
            m = re.match(r"^(\d+(?:\.\d+)?)([smhd]?)$", x)
            if m:
                return float(m[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]] <= MAX_TIMEOUT
            if not x.startswith("-"):
                break
    return False


def size_of(word, cwd):
    path = os.path.expanduser(word.lstrip("<"))
    if not path or path.startswith("-"):
        return 0
    path = os.path.join(cwd, path)
    names = glob.glob(path)[:500] if re.search(r"[*?\[]", path) else [path]
    return sum(os.path.getsize(n) for n in names if os.path.isfile(n))


def heavy_file(command, cwd):
    variables = dict(re.findall(r"(?:^|[;&\s])(\w+)=[\"']?([^\s;&|\"'$()`]+)", command))
    command = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: variables.get(m[1] or m[2], m[0]), command)
    for words, _ in shared.segments(command):
        if words[0] == "cd" and len(words) > 1:
            cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(words[1])))
            continue
        i = 0
        while i < len(words) and (words[i] in SKIP or re.match(r"^\w+=", words[i])
                                  or words[i].startswith("-") or words[i].rsplit("/", 1)[-1] == "timeout"
                                  or re.match(r"^\d+(\.\d+)?[smhd]?$", words[i])):
            i += 1
        if i >= len(words) or words[i].rsplit("/", 1)[-1] not in TOOLS or limited(words[:i]):
            continue
        size = sum(size_of(w, cwd) for w in words[i + 1:] if not re.match(r"^\d*>", w))
        slow = any(int(n) >= 50 for w in words[i + 1:] for n in REPEAT.findall(w))
        if size > (MAX_FILE_REPEAT if slow else MAX_FILE):
            return words[i], size / MB, slow
    return None


def heavy_python(command):
    for m in PYTHON.finditer(command):
        rest = m["rest"]
        here = re.search(r"<<-?\s*['\"]?(\w+)", rest)
        if here:
            body = re.split(r"\n\s*" + re.escape(here[1]) + r"(?=\n|$)", command[m.end():], maxsplit=1)[0]
        elif re.search(r"(^|\s)-\w*c(\s|$)", rest):
            body = command[m.start("rest"):]
        else:
            continue
        if WALK.search(body) and not limited(m["before"].split()):
            return True
    return False


def main():
    data = json.load(sys.stdin)
    command = (data.get("tool_input") or {}).get("command") or ""
    command = " ".join(command) if isinstance(command, list) else command
    cwd = data.get("cwd") or os.getcwd()
    found = heavy_file(command, cwd)
    if found:
        tool, size, slow = found
        print(
            f"blocked: {tool} reads {size:.0f} MB with no time limit"
            + (" and a large counted repeat such as {0,500}, which is very slow" if slow else "")
            + f". It can use a core for hours. Start it with `timeout 60` (at most {MAX_TIMEOUT} s), search a "
            "smaller file, or search a fixed string first (rg -F) and cut the text around the match with Python.",
            file=sys.stderr,
        )
        sys.exit(2)
    if heavy_python(command):
        print(
            "blocked: inline Python walks a folder tree with no time limit (recursive glob, rglob or os.walk). "
            "It also walks node_modules and can use a core for hours. Use fd -d <depth> 'name' <folder>, or "
            f"start it with `timeout 60 python3 ...` (at most {MAX_TIMEOUT} s).",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
