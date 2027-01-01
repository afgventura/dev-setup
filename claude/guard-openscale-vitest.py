#!/usr/bin/env python3
"""PreToolUse hook: in openscale, vitest runs only through vitest-capped (memory and time limited).

Why: on 2026-12-24 an orphaned vitest worker filled all 64 GB of this machine and locked it up.
"""
import json
import os
import re
import shlex
import sys

SKIP = {"env", "nohup", "exec", "command", "time", "nice", "setsid", "stdbuf", "timeout",
        "npx", "pnpm", "pnpx", "bunx", "bun", "yarn", "npm", "node", "x", "dlx", "run"}
VITEST = {"vitest", "vitest.mjs", "vitest.js"}
SHELL = {"then", "do", "else", "if", "while", "until", "!", "{"}


def strip_data(cmd):
    cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n.*?\n\1(?=\n|$)", r"\2", cmd, flags=re.S)
    return re.sub(r"'[^']*'|\"[^\"]*\"", "Q", cmd)


def uncapped(words):
    package_runner = False
    for w in words:
        base = os.path.basename(w)
        if base in VITEST:
            return True
        if package_runner and w in ("test", "t"):
            return True
        if base in ("pnpm", "npm", "yarn", "bun"):
            package_runner = True
        if (base in SKIP or w in SHELL or w.startswith("-") or re.match(r"^\w+=", w)
                or re.match(r"^\d+(\.\d+)?[smhd]?$", w)):
            continue
        return False
    return False


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    cmd = (data.get("tool_input") or {}).get("command", "")
    if isinstance(cmd, list):
        cmd = " ".join(cmd)
    if not isinstance(cmd, str) or not re.search(r"Workspace/openscale\b", f"{data.get('cwd') or ''}\n{cmd}"):
        return 0
    for segment in re.split(r"[;&|()\n]+", strip_data(cmd)):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        if uncapped(words):
            sys.stderr.write(
                "blocked: vitest without a memory limit is forbidden in openscale. On 2026-12-24 one worker "
                "reading an endless stream filled all 64 GB of this machine and locked it up. Run the same "
                "thing with `vitest-capped` in place of `pnpm exec vitest`, on the files you need: "
                "`vitest-capped run src/foo.test.ts` (6 GB, 15 minutes). Exit 137 means it hit the limit: "
                "fix the test, don't retry or go around the limit. Never write a test with an endless "
                "stream or loop; make it finite.\n")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
