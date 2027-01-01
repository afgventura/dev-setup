#!/usr/bin/env python3
"""PreToolUse hook (Bash, Monitor): no TypeScript typecheck on this machine.

A typecheck of a large repo (HaloAI apps/web above all) saturates CPU and memory
on this shared VM, and the VM had to be restarted on 2026-12-04. Typechecks run
in CI. Blocks: tsc, tsgo, vue-tsc (direct, npx, pnpm exec, node .../tsc), and any
package-runner call of a typecheck script (pnpm typecheck, pnpm -r typecheck,
pnpm --filter web typecheck:app, turbo run typecheck, bun run type-check, ...).
Reading or searching text that mentions typecheck (rg, cat, git log ...) is fine.
Exit 2 = block the call and hand the message back to the model.
"""
import json
import re
import shlex
import sys

BINS = {"tsc", "tsgo", "vue-tsc", "tsc-files", "tsc-watch", "tsc-alias-check"}
RUNNERS = {"pnpm", "pnpx", "npm", "npx", "yarn", "bun", "bunx", "turbo", "nx",
           "corepack", "node", "deno", "make", "just", "lerna"}
SCRIPT = re.compile(
    r"^(\S*#)?(typecheck|type-check|types?:check|check-?types|check:types|tsc|tsgo|vue-tsc)(:\S*)?$",
    re.I)
READERS = {"rg", "grep", "egrep", "fd", "find", "cat", "less", "head", "tail", "sed",
           "awk", "echo", "printf", "git", "gh", "ls", "jq", "wc", "which", "type",
           "man", "pgrep", "pkill", "kill", "ps", "ledger", "tmux", "cmx"}
PREFIX = {"sudo", "command", "time", "nice", "exec", "env", "timeout", "caffeinate",
          "nohup", "ionice", "xargs"}


def segments(cmd):
    """Split on shell operators outside quotes; quoted text stays one word."""
    cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", cmd, flags=re.S)
    cmd = cmd.replace("$(", " ( ").replace("`", " ; ").replace("\n", " ; ")
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = cmd.replace("'", " ").replace('"', " ").split()
    words = []
    for tok in tokens:
        if tok and set(tok) <= set(";&|()"):
            if words:
                yield " ".join(words), words
            words = []
        else:
            words.append(tok)
    if words:
        yield " ".join(words), words


def hit(cmd):
    for seg, w in segments(cmd):
        while w and (w[0] in PREFIX or re.match(r"^\w+=", w[0]) or w[0].startswith("-")
                     or re.match(r"^\d+[smh]?$", w[0])):
            w.pop(0)
        if not w:
            continue
        base = [x.rsplit("/", 1)[-1] for x in w]
        if base[0] in READERS:
            continue
        if base[0] in ("bash", "sh", "zsh") and "-c" in w:
            inner = w[w.index("-c") + 1] if w.index("-c") + 1 < len(w) else ""
            found = hit(inner)
            if found:
                return found
            continue
        if any(b in BINS for b in base):
            return seg
        if base[0] in RUNNERS and any(SCRIPT.match(x) for x in w[1:]):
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
            f"blocked: typecheck is forbidden on this machine ({found!r}). tsc/tsgo/vue-tsc and "
            "typecheck scripts saturate the shared VM (it had to be restarted on 2026-12-04), "
            "HaloAI above all. Do not run it in another form. Do not start CI on a "
            "feature branch for it either (owner rule). Validate with the change's own targeted "
            "test or script, then merge. The candidate train typechecks the commit on main.",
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
