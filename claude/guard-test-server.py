#!/usr/bin/env python3
import json
import os
import re
import shlex
import sys

WRAPPERS = {"env", "nohup", "exec", "command", "time", "nice", "setsid", "stdbuf", "caffeinate", "ionice", "systemd-run", "sudo", "do", "then", "else", "if", "while", "!", "{"}
PACKAGE_RUNNERS = {"npx", "pnpm", "pnpx", "bunx", "bun", "yarn", "npm"}
SERVER_SCRIPTS = re.compile(r"^(dev|start|serve|preview)(:[\w:-]+)?$")
VALUE_FLAGS = {"-F", "--filter", "-C", "--dir", "--cwd", "--prefix", "-w", "--workspace", "-n", "-c", "-p", "--property", "--unit", "-u"}
SERVER_TOOLS = {"next": {"dev", "start"}, "vite": {"preview", "dev", "serve"}, "nuxt": {"dev", "start", "preview"}, "nitro": {"dev", "preview"}, "nitropack": {"dev", "preview"}, "vinxi": {"dev", "start"}, "astro": {"dev", "preview"}}
BUILT_SERVER = re.compile(r"(^|/)\.output/server/index\.m?js$")


def strip_data(cmd):
    cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", cmd, flags=re.S)
    return re.sub(r"'[^']*'|\"[^\"]*\"", "", cmd)


def starts_server(words):
    i = 0
    runner = False
    while i < len(words):
        w = words[i]
        base = os.path.basename(w)
        if w in VALUE_FLAGS:
            i += 2
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w.startswith("-"):
            i += 1
            continue
        if base in WRAPPERS:
            i += 1
            continue
        if base == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1
            continue
        if base == "node":
            return any(BUILT_SERVER.search(x) for x in words[i + 1 :])
        if base in PACKAGE_RUNNERS:
            runner = True
            i += 1
            if base == "bun" and any(BUILT_SERVER.search(x) for x in words[i:]):
                return True
            continue
        if runner and w in {"run", "exec", "x", "dlx"}:
            i += 1
            continue
        if base in SERVER_TOOLS:
            return any(r in SERVER_TOOLS[base] for r in words[i + 1 :])
        return runner and bool(SERVER_SCRIPTS.match(w))
    return False


def is_web_build(words, folder):
    runner = False
    web = bool(re.search(r"/apps/web(/|$)", folder))
    i = 0
    while i < len(words):
        w = words[i]
        base = os.path.basename(w)
        if w in {"-F", "--filter", "-C", "--dir", "--cwd", "--prefix"} and i + 1 < len(words):
            web = web or is_web_name(words[i + 1])
            i += 2
            continue
        if re.match(r"^(--filter|--dir|--cwd|--prefix)=", w):
            web = web or is_web_name(w.split("=", 1)[1])
            i += 1
            continue
        if w in {"-r", "--recursive"} and runner:
            web = web or os.path.isdir(os.path.join(folder, "apps/web"))
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=|^\d+$", w) or w.startswith("-") or base in WRAPPERS:
            i += 1
            continue
        if base == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1
            continue
        if base == "docker":
            rest = words[i + 1 :]
            return "build" in rest and any("apps/web" in x for x in rest)
        if base in PACKAGE_RUNNERS:
            runner = True
            i += 1
            continue
        if runner and w in {"run", "exec", "x", "dlx"}:
            i += 1
            continue
        if base == "vite":
            rest = words[i + 1 :]
            own_config = any(x in {"--config", "-c"} or x.startswith("--config=") for x in rest)
            return web and "build" in rest and not own_config
        return runner and web and w in {"build", "build:render"}
    return False


def is_web_name(name):
    return name in {"web", "@haloai/web"} or bool(re.search(r"(^|/)apps/web/?$", name))


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    cmd = data.get("tool_input", {}).get("command", "")
    if isinstance(cmd, list):
        cmd = " ".join(cmd)
    if not isinstance(cmd, str):
        return 0
    wrapped = re.match(r"^(?:/bin/|/usr/bin/)?(?:bash|sh|zsh)\s+(?:-lc|-c)\s+(['\"])(.*)\1\s*$", cmd, flags=re.S)
    if wrapped:
        cmd = wrapped.group(2)
    folder = data.get("cwd") or os.getcwd()
    for segment in re.split(r"[;&|()\n]+", strip_data(cmd)):
        try:
            words = shlex.split(segment, posix=True)
        except ValueError:
            words = segment.split()
        if len(words) > 1 and words[0] == "cd":
            folder = os.path.normpath(os.path.join(folder, os.path.expanduser(words[1])))
            continue
        if is_web_build(words, folder):
            sys.stderr.write(
                "blocked: a full web build is forbidden on cmx. It needs up to 14 GB and slows every session "
                "(owner decision, Gery, 2027-01-01). Merge to main: the "
                "candidate train does the type check and the web build. Never start CI on a branch. A build with its own --config, such as a playground page, is "
                "allowed. There is no override for agents.\n"
            )
            return 2
        if starts_server(words):
            sys.stderr.write(
                "blocked: web test servers are forbidden on cmx. They use too much memory, and old ones ran for days "
                "(owner decision, Gery, 2027-01-01). Check the change with a proof script, with the playground page "
                "(build.sh), or on the live app after the release. There is no override for agents.\n"
            )
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
