#!/usr/bin/env python3
import json
import os
import re
import shlex
import subprocess
import sys
import time

TIMING_DIR = "/tmp/claude-search-timing"
LIMIT = int(os.environ.get("CLAUDE_SEARCH_MAX_TRACKED_FILES", "20000"))
TOOLS = {"rg", "fd", "fdfind", "ag", "ack"}
LIGHT = {"cd", "cat", "head", "tail", "wc", "sed", "awk", "sort", "uniq", "cut", "jq", "echo",
         "printf", "ls", "tr", "xargs", "true", "column", "less", "nl", "basename", "dirname"}
RG_VALUE_OPTS = {
    "-g", "--glob", "--iglob", "-t", "--type", "-T", "--type-not", "-m", "--max-count",
    "-A", "-B", "-C", "--after-context", "--before-context", "--context", "-j", "--threads",
    "-M", "--max-columns", "--max-depth", "-d", "--sort", "--sortr", "-r", "--replace",
    "-E", "--encoding", "--type-add", "--max-filesize", "--color", "--colors", "--pre",
    "--pre-glob", "--path-separator", "--field-match-separator", "--field-context-separator",
    "--context-separator", "--engine", "--dfa-size-limit", "--regex-size-limit",
}
FD_VALUE_OPTS = {
    "-e", "--extension", "-t", "--type", "-E", "--exclude", "-d", "--max-depth",
    "--min-depth", "--exact-depth", "-x", "--exec", "-X", "--exec-batch", "-j", "--threads",
    "-S", "--size", "--changed-within", "--changed-before", "-o", "--owner", "--base-directory",
    "--search-path", "--color", "-c", "--max-results", "--format", "--batch-size",
}


def tracked_files(path, cwd):
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    if os.path.isfile(full):
        return 0
    if not os.path.isdir(full):
        return 0
    try:
        top = subprocess.run(
            ["git", "-C", full, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=3,
        ).stdout.strip()
        if not top:
            return 0
        out = subprocess.run(
            ["git", "-C", full, "ls-files", "--", "."],
            capture_output=True, timeout=5,
        ).stdout
        return out.count(b"\n")
    except Exception:
        return 0


def search_roots(words):
    tool = words[0].rsplit("/", 1)[-1]
    value_opts = FD_VALUE_OPTS if tool in ("fd", "fdfind") else RG_VALUE_OPTS
    positionals, pattern_given, i = [], False, 1
    while i < len(words):
        w = words[i]
        if w == "--":
            positionals.extend(words[i + 1:])
            break
        if tool == "rg" and w in ("-e", "--regexp", "-f", "--file"):
            pattern_given = True
            i += 2
            continue
        if tool in ("fd", "fdfind") and w in ("--search-path", "--base-directory"):
            if i + 1 < len(words):
                positionals.append(words[i + 1])
            i += 2
            continue
        if w in value_opts:
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        positionals.append(w)
        i += 1
    if tool in ("rg", "ag", "ack") and not pattern_given:
        positionals = positionals[1:]
    if tool in ("fd", "fdfind"):
        positionals = positionals[1:]
    return positionals or ["."]


def segments(command):
    command = " ".join(command) if isinstance(command, list) else command
    command = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", command, flags=re.S)
    command = command.replace("$(", " ( ").replace("`", " ; ").replace("\n", " ; ")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    words, prev = [], None
    for tok in tokens:
        if tok and set(tok) <= set(";&|()"):
            if words:
                yield words, prev == "|"
            words, prev = [], tok
        else:
            words.append(tok)
    if words:
        yield words, prev == "|"


def clean(words):
    words = [w for w in words if not re.match(r"^\d*[<>]{1,2}&?", w)]
    while words and (words[0] in ("sudo", "command", "time", "nice", "timeout") or re.match(r"^\w+=", words[0]) or re.match(r"^\d+[smh]?$", words[0])):
        words.pop(0)
    return words


def search_only(command):
    for words, _ in segments(command):
        words = clean(words)
        if words and words[0].rsplit("/", 1)[-1] not in TOOLS | LIGHT:
            return False
    return True


def bash_searches(command, cwd):
    for words, piped in segments(command):
        words = clean(words)
        if words and words[0] == "cd":
            target = os.path.expanduser(words[1]) if len(words) > 1 else os.path.expanduser("~")
            cwd = target if os.path.isabs(target) else os.path.normpath(os.path.join(cwd, target))
            continue
        if words and words[0].rsplit("/", 1)[-1] in TOOLS:
            if any(w in ("--files-from", "--version", "-V", "--help", "-h") for w in words[1:]):
                continue
            roots = search_roots(words)
            if piped and roots == ["."]:
                continue
            yield words[0].rsplit("/", 1)[-1], roots, cwd


def main():
    data = json.load(sys.stdin)
    cwd = data.get("cwd") or os.getcwd()
    tool_input = data.get("tool_input", {})
    checks = []
    if data.get("tool_name") == "Grep":
        checks.append(("Grep tool", [tool_input.get("path") or "."], cwd))
    else:
        checks.extend(bash_searches(tool_input.get("command", ""), cwd))
    for tool, roots, root_cwd in checks:
        total = sum(tracked_files(os.path.expanduser(r), root_cwd) for r in roots)
        if total > LIMIT:
            print(
                f"blocked: {tool} over {' '.join(roots)} scans {total} tracked files (limit {LIMIT}). "
                "A repo-wide search is slow and loads the machine, which delays urgent work. "
                "Search the folder that owns the code, for example apps/walex, apps/web/src/models/room, "
                "packages/room-state, or infra/app-runtime-jkt. If you do not know the folder, list the "
                "top level first (ls apps packages infra) and pick one.",
                file=sys.stderr,
            )
            sys.exit(2)
    timed = data.get("tool_name") == "Grep" or search_only(tool_input.get("command", ""))
    if checks and timed and data.get("tool_use_id"):
        try:
            os.makedirs(TIMING_DIR, exist_ok=True)
            with open(os.path.join(TIMING_DIR, data["tool_use_id"]), "w") as f:
                f.write(repr(time.time()))
        except OSError:
            pass
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
