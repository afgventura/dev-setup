#!/usr/bin/env python3
"""One PreToolUse hook that runs every command guard in a single process.

Each guard used to be its own hook, so every command started 7 programs (about
0.6 s of CPU). The Python guards are loaded unchanged from this folder. The two
shell guards are ported below, pattern for pattern; keep them in step with
guard-search.sh and guard-govisa-heavy-node.sh, which Codex still runs.

Exit 2 = block, with each guard's message on stderr. A guard that fails is
skipped, as before. Test: test-guard-all.py in this folder.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASH_AND_MONITOR = ("guard-typecheck.py", "guard-vite-dev.py", "guard-test-server.py", "guard-kill.py", "guard-openscale-vitest.py", "guard-go.py",
                    "guard-heavy-search.py", "guard-branch-ci.py")
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1(?=\n|$)", re.S)
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def command_of(data):
    c = data.get("tool_input", {}).get("command", "")
    return " ".join(c) if isinstance(c, list) else c


def grep(pattern, text):
    """grep -E: line by line, so no match ever spans a newline."""
    return any(re.search(pattern, line) for line in text.split("\n"))


def home_rm(c):
    c = re.sub(r"<<-?\s*[\x27\"]?(\w+)[\x27\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", c, flags=re.S)
    c = c.replace("\x27", "").replace("\"", "")
    root = r"(~|\$\{?HOME\}?|/(home|Users)/[^/\s]+)"
    protected = re.compile(r"^(/\*?|" + root + r"/?\*?|" + root + r"/[^/\s]+/?\*?)$")
    for seg in re.split(r"&&|\|\||[;&|\n()]", c):
        w = seg.split()
        while w and (w[0] in ("sudo", "command") or re.match(r"^\w+=", w[0])):
            w.pop(0)
        if not w or w[0] != "rm":
            continue
        a = w[1:]
        if not any(re.match(r"^-[a-zA-Z]*[rR]", x) or x == "--recursive" for x in a):
            continue
        for x in a:
            if not x.startswith("-") and protected.match(x):
                return x
    return None


def home_search(c):
    c = re.sub(r"<<-?\s*[\x27\"]?(\w+)[\x27\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", c, flags=re.S)
    c = c.replace("\x27", "").replace("\"", "")
    root = r"(~|\$\{?HOME\}?|/(home|Users)/[^/\s]+)"
    wide = re.compile(r"^(/|" + root + r"/?|" + root + r"/Workspace/?)$")
    tools = {"fd", "fdfind", "rg", "find", "grep", "egrep", "ag", "ack", "du", "tree", "locate"}
    for seg in re.split(r"&&|\|\||[;&|\n()]", c):
        w = seg.split()
        while w and (w[0] in ("sudo", "command", "time", "nice") or re.match(r"^\w+=", w[0])):
            w.pop(0)
        if not w:
            continue
        t = w[0].rsplit("/", 1)[-1]
        if t == "ls" and not any(re.match(r"^-[a-zA-Z]*R", x) for x in w[1:]):
            continue
        if t not in tools and t != "ls":
            continue
        if t == "find" and re.search(r"-maxdepth\s+[012](\s|$)", seg):
            continue
        if t == "du" and re.search(r"(-s\b|--max-depth[= ]?[01]\b|-d\s*[01]\b)", seg):
            continue
        for x in w[1:]:
            if not x.startswith("-") and wide.match(x):
                return t + " " + x
    return None


def search_guard(data):
    c = command_of(data)
    hit = home_rm(c)
    if hit:
        return 'blocked: recursive rm on $home_rm would delete the home folder or a whole folder under it (credentials, sessions, checkouts). Delete only files inside your own run folder, or write to a new folder instead.'.replace("$home_rm", hit)
    hit = home_search(c)
    if hit:
        return "blocked: '$home_search' searches the whole home folder (every checkout and worktree) and can overload this machine. Search one project or one run folder instead, for example: fd -j 2 'name' .tmp/onboarding-loop/<client>  or  rg -j 2 -n 'pattern' <path>.".replace("$home_search", hit)
    bare = QUOTED.sub("", HEREDOC.sub("", c)).rstrip("\n")
    if not bare:
        return None
    if grep('(^|[;&|(]|\\s)grep(\\s+[^|;&\\s]+)*\\s+(-[a-zA-Z]*[rR][a-zA-Z]*|--(dereference-)?recursive)(\\s|$)', bare):
        return "blocked: recursive grep walks node_modules and every worktree. Use rg (respects .gitignore): rg -n 'pattern' path  — or the Grep tool."
    if grep('(^|[;&|(]|\\s)find\\s+[^|;&]*', bare) and not grep('(^|[;&|(]|\\s)find\\s+[^|;&]*-maxdepth\\s+[012](\\s|$)', bare):
        return "blocked: find walks node_modules and every worktree. Use fd (respects .gitignore): fd 'name' path  — or the Glob tool. (find with -maxdepth 0-2 is allowed.)"
    if grep('HALOAI_ALLOW_VITE_DEV|(^|[;&|(]|\\s)(npx\\s+|pnpm\\s+(exec\\s+)?|bunx\\s+|bun\\s+x\\s+)?vite(\\s+(dev|serve|--host|--port|--open)|\\s*$|\\s*[;&|])|(^|[;&|(]|\\s)pnpm(\\s+(-F|--filter)\\s+\\S+)?\\s+(run\\s+)?dev(\\s|$)', bare) and not grep('scripts/generate-routes\\.sh|wifi-e2e/scripts/dev-server\\.sh', bare):
        return 'blocked: local dev servers are disabled on this machine (device-hygiene). Validate on https://staging.haloai.co.id or production via Chrome MCP; for a build use `vite build`. HALOAI_ALLOW_VITE_DEV is reserved for scripts/generate-routes.sh and apps/wifi-e2e/scripts/dev-server.sh — a server started any other way is killed by the watchdog.'
    return None

def govisa_guard(data):
    c = re.sub(r"^(?:/bin/)?(?:bash|sh|zsh)\s+(?:-lc|-c)\s+", "", command_of(data))
    c = QUOTED.sub("", HEREDOC.sub("", c)).rstrip("\n")
    if not c or "Workspace/govisa" not in (data.get("cwd", "") or "") + c or "GOVISA_ALLOW_HEAVY" in c:
        return None
    if grep('typecheck-gate(\\.mjs)?', c) or grep('(^|[;&|(])\\s*(npx\\s+|npm\\s+(exec|x)\\s+|pnpm\\s+(exec\\s+)?|yarn\\s+(exec\\s+)?|bunx\\s+|bun\\s+x\\s+)?(\\./)?(node_modules/\\.bin/)?tsc(\\s|$)', c):
        return "blocked: a whole-repo tsc in govisa pins a core at ~100% for minutes and holds a multi-GB heap (this is the `node` at ~92% CPU). Don't run it here. Lint the changed files instead (`npx eslint <files>` from apps/web), run targeted tests (`npx jest <path> --ci`), or let CI do the typecheck. Override deliberately with GOVISA_ALLOW_HEAVY=1."
    if grep('jest-gate(\\.mjs)?', c):
        return 'blocked: scripts/jest-gate.mjs runs all ~460 suites and spawns a worker per core. Run a targeted file instead: `npx jest <path> --ci`. Override with GOVISA_ALLOW_HEAVY=1.'
    if grep('(^|[;&|(])\\s*(npx\\s+|pnpm\\s+(exec\\s+)?|yarn\\s+|bunx\\s+)?next\\s+build(\\s|$)', c):
        return 'blocked: `next build` in govisa is a multi-minute full compile and is never run locally here (deploys go through GitHub Actions). Override with GOVISA_ALLOW_HEAVY=1.'
    return None


def run_python(name, raw):
    path = os.path.join(HERE, name)
    module_name = "guard_" + re.sub(r"\W", "_", name)
    loader = importlib.machinery.SourceFileLoader(module_name, path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(module_name, loader))
    stdin, stderr = sys.stdin, sys.stderr
    sys.stdin, sys.stderr = io.StringIO(raw), io.StringIO()
    try:
        loader.exec_module(module)
        code = module.main()
    except SystemExit as e:
        code = e.code
    except Exception:
        code = 0
    finally:
        message, sys.stdin, sys.stderr = sys.stderr.getvalue(), stdin, stderr
    return message.strip() if code == 2 else None


def run_port(guard, data):
    try:
        return guard(data)
    except Exception:
        return None


def blocks(raw):
    data = json.loads(raw)
    tool = data.get("tool_name")
    found = []
    if tool in ("Bash", "Monitor"):
        found += [run_python(name, raw) for name in BASH_AND_MONITOR]
    if tool == "Bash":
        found += [run_port(govisa_guard, data), run_port(search_guard, data)]
    if tool in ("Bash", "Grep"):
        found.append(run_python("guard-wide-search.py", raw))
    return [message for message in found if message]


if __name__ == "__main__":
    try:
        messages = blocks(sys.stdin.read())
    except Exception:
        sys.exit(0)
    if messages:
        print("\n".join(messages), file=sys.stderr)
        sys.exit(2)
