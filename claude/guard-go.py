#!/usr/bin/env python3
"""PreToolUse hook (Bash, Monitor): no go vet or go build on this machine.

They compile whole module trees and take many cores on this shared VM. CI does
both. Targeted go test is allowed. Builds inside a script, a commit hook, ssh or
docker are not seen by this hook. Exit 2 = block, with the reason on stderr.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import sys

BLOCKED = {"vet", "build"}
ELSEWHERE = {"ssh", "docker", "podman", "kubectl", "gcloud"}
_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-typecheck.py")
_loader = importlib.machinery.SourceFileLoader("guard_typecheck_words", _path)
shared = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(shared)


def go_command(words):
    """The subcommand after `go`, past go's own flags (-C takes a folder)."""
    i = 0
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] == "-C" else 1
    if words[i:i + 1] == ["tool"]:
        i += 1
    return words[i] if i < len(words) else ""


def hit(cmd):
    for seg, w in shared.segments(cmd):
        while w and (w[0] in shared.PREFIX or w[0] in ("{", "!", "if", "then", "do", "else", "while", "until")
                     or re.match(r"^\w+=", w[0]) or w[0].startswith("-") or re.match(r"^\d+[smh]?$", w[0])):
            w.pop(0)
        if not w:
            continue
        base = [x.rsplit("/", 1)[-1] for x in w]
        if base[0] in shared.READERS | ELSEWHERE:
            continue
        shell_c = next((i for i, x in enumerate(w) if re.match(r"^-[a-z]*c$", x)), None)
        if base[0] in ("bash", "sh", "zsh") and shell_c is not None:
            found = hit(" ".join(w[shell_c + 1:shell_c + 2]))
            if found:
                return found
            continue
        for i, name in enumerate(base):
            if name == "go" and go_command(w[i + 1:]) in BLOCKED:
                return seg
    return None


def main():
    data = json.load(sys.stdin)
    ti = data.get("tool_input", {}) or {}
    cmd = ti.get("command") or ti.get("cmd") or ""
    cmd = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
    found = hit(cmd)
    if found:
        print(
            f"blocked: go vet and go build are forbidden on this machine ({found!r}). They compile whole "
            "module trees and slow down everybody on this shared VM. Do not run them in another form. Run the "
            "targeted test of the package that you changed (go test ./path/to/package), and let CI build and "
            "vet the pushed branch (gh run view / gh pr checks).",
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
