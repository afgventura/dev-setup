#!/usr/bin/env python3
import json
import os
import re
import shlex
import sys

ALLOWED_SUBCOMMANDS = {"build", "preview", "optimize"}
RUNNER_SUBCOMMANDS = {"exec", "x", "dlx", "run"}
WRAPPERS = {"env", "nohup", "exec", "command", "time", "nice", "setsid", "stdbuf", "caffeinate"}
RUNNERS = {"npx", "pnpm", "pnpx", "bunx", "bun", "yarn", "npm", "node", "tsx"}
VITE_NAMES = {"vite", "vite.js", "vite.mjs", "vite.cjs"}


def strip_data(cmd):
    cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", cmd, flags=re.S)
    return re.sub(r"'[^']*'|\"[^\"]*\"", "", cmd)


def is_vite_dev(words):
    i = 0
    while i < len(words):
        w = words[i]
        base = os.path.basename(w)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w.startswith("-"):
            i += 1
            continue
        if base in WRAPPERS or base in RUNNERS or w in RUNNER_SUBCOMMANDS:
            i += 1
            continue
        if base == "timeout" and i + 1 < len(words):
            i += 2
            continue
        if base in VITE_NAMES:
            rest = [r for r in words[i + 1 :] if not r.startswith("-")]
            return not any(r in ALLOWED_SUBCOMMANDS for r in rest)
        return False
    return False


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    cmd = data.get("tool_input", {}).get("command", "")
    if isinstance(cmd, list):
        cmd = " ".join(cmd)
    if not isinstance(cmd, str) or "vite" not in cmd:
        return 0
    cmd = re.sub(r"^(?:/bin/)?(?:bash|sh|zsh)\s+(?:-lc|-c)\s+", "", cmd)
    for segment in re.split(r"[;&|()\n]+", strip_data(cmd)):
        try:
            words = shlex.split(segment, posix=True)
        except ValueError:
            words = segment.split()
        if is_vite_dev(words):
            sys.stderr.write(
                "blocked: the vite dev server is forbidden on this machine. "
                "One vite dev server for apps/web holds about 5 GB of RAM and filled the swap on 2026-12-09. "
                "Validate with a production-data script instead. "
                "There is no override for agents. Gery starts it by hand when needed.\n"
            )
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
