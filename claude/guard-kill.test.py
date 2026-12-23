#!/usr/bin/env python3
"""Tests for guard-kill.py. Danger is exercised only as JSON on the hook's
stdin — the commands below are never run. Run: python3 guard-kill.test.py"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "guard-kill.py")


def run(cmd):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})
    p = subprocess.run(["python3", HOOK], input=payload, capture_output=True,
                       text=True, timeout=10)
    return p.returncode, p.stderr


BLOCK = [
    # the two real commands
    "timeout 5 ps -o pid,ppid,pgid,cmd -p 1575068; timeout 5 kill -9 -1575068 2>/dev/null; echo killed-orphan-group",
    "timeout 5 kill -9 -1483831 -1496010 2>/dev/null; echo done",
    # path forms (external even without a wrapper)
    "/usr/bin/kill -9 -123",
    "/bin/kill -TERM -123",
    "/usr/bin/kill -123",
    "/usr/bin/kill -s KILL -123",
    # signal option then a negative pid
    "timeout 5 kill -9 -123",
    "timeout -k 2 5 kill -9 -123",
    "timeout --signal=KILL 5 /usr/bin/kill -123",
    "timeout 5s kill -TERM -123",
    "/usr/bin/kill -s TERM -123",
    # wrappers, options and nested wrappers
    "env kill -9 -123",
    "env A=b kill -9 -123",
    "env -i kill -9 -123",
    "nice kill -9 -123",
    "nice -n 10 kill -9 -123",
    "ionice -c 2 -n 4 kill -9 -123",
    "nohup kill -9 -123",
    "setsid kill -9 -123",
    "stdbuf -oL kill -9 -123",
    "sudo kill -9 -123",
    "sudo -u root kill -9 -123",
    "exec kill -9 -123",
    "timeout 5 nice -n 10 env A=b kill -9 -123",
    "sudo timeout 5 kill -9 -123",
    "xargs -a pids kill -9 -123",
    "xargs -0 sh -c '/usr/bin/kill -9 -123'",
    # variable pids
    "timeout 5 kill -9 -$PGID",
    "timeout 5 kill -9 -\"$pid\"",
    "timeout 5 kill -9 -${p}",
    "timeout 5 kill -9 -$(cat pgid.txt)",
    "/usr/bin/kill -9 -$pid",
    # subshell / command substitution / pipelines / lists
    "echo $(timeout 5 kill -9 -123)",
    "echo `timeout 5 kill -9 -123`",
    "false || timeout 5 kill -9 -123",
    "true && timeout 5 kill -9 -123; echo x",
    "ps aux | timeout 5 kill -9 -123",
    "timeout 5 kill -9 -123 | cat",
    "(timeout 5 kill -9 -123)",
    # shells -c: only an external kill inside is dangerous; a plain
    # `bash -c 'kill -9 -123'` still resolves to the builtin (allow, below)
    "zsh -c 'timeout 5 kill -9 -123'",
    "timeout 5 bash -c '/usr/bin/kill -TERM -123'",
    "bash -c 'echo a; timeout 5 kill -9 -123'",
    "eval 'timeout 5 kill -9 -123'",
    # find -exec
    "find . -exec kill -9 -123 {} \\;",
    "find . -name x -exec /usr/bin/kill -9 -123 {} +",
    "find . -exec timeout 5 kill -9 -123 {} \\;",
    "fd -x kill -9 -123",
    "fd -x /usr/bin/kill -9 -123",
    # pid -1 (everything) for the builtin too
    "kill -1",
    "kill -9 -1",
    "kill -- -1",
    "kill -KILL -1",
    "kill -s 9 -1",
    "timeout 5 kill -9 -1",
    "kill -9 123 -1",
    # signal 0 is still the external parse trap
    "timeout 5 kill -0 -123",
    # redirections
    "timeout 5 kill -9 -123 >/dev/null 2>&1",
    "timeout 5 kill -9 -123 2>/dev/null",
    # heredoc fed to a shell
    "bash <<'EOF'\ntimeout 5 kill -9 -123\nEOF",
    "sh <<EOF\n/usr/bin/kill -9 -123\nEOF",
    # review fixes (2026-12-23 round 2)
    'echo "$(timeout 5 kill -9 -1575068)"',
    'out="$(timeout 5 kill -9 -$pg 2>&1)"; echo $out',
    'x=$(timeout 5 kill -9 -$pg)',
    'x=$(timeout 5 kill -9 -"$pg")',
    'x="$(timeout 5 kill -9 -123)"',
    'echo "`timeout 5 kill -9 -123`"',
    'echo "$(echo ")"; timeout 5 kill -9 -123)"',
    'echo "$(timeout 5 kill -9 -123; echo ")")"',
    "ps | xargs -I{} kill -9 -{}",
    "ps | xargs -I% kill -9 -%",
    "ps | xargs -I{pid} kill -9 -{pid}",
    "ps | xargs --replace={} kill -9 -{}",
    "ps | xargs -I {} kill -9 -{}",
    "find . -exec kill -9 -{} \\;",
    "find . -exec kill -9 -123 {} \\;",
    # argv-list form is joined by the hook; a list command with a shell -c
    # inner string dangerous on its own is tested via the string form above
]

ALLOW = [
    "kill -9 -- -123",
    "timeout 5 kill -9 -- -1575068",
    "/usr/bin/kill -9 -- -123",
    "timeout 5 kill -9 -- -$PGID",
    "kill -- -$pid",
    # builtin: negative pgid is fine in the shell
    "kill -9 -123",
    "kill -TERM -123",
    "kill -$pid",
    "kill -9 -\"$pid\"",
    "builtin kill -9 -123",
    "command kill -9 -123",  # forces the builtin unless -p/-v given
    # builtin kill inside -c / subshell / eval is still the builtin
    "bash -c 'kill -9 -123'",
    "sh -c \"kill -9 -123\"",
    "bash -lc 'kill -9 -123'",
    "/bin/bash -c 'kill -TERM -123'",
    "eval 'kill -9 -123'",
    "(kill -9 -123)",
    "bash <<'EOF'\nkill -9 -123\nEOF",
    "timeout 5 bash -c 'kill -9 -123'",  # timeout runs bash; bash's kill is the builtin
    "find . -exec kill -9 {} \\;",  # placeholder pids are positive
    "kill -9 -$pid",
    "kill -s TERM -123",
    # signal option with positive pids
    "kill -9 1234",
    "kill -1 1234",  # SIGHUP to one pid
    "/usr/bin/kill -1 1234",
    "timeout 5 kill -1 1234",
    "kill -KILL 123",
    "kill -s TERM 123",
    "kill -s 9 123",
    "kill -n 9 123",
    "kill -- 123",
    "kill 123 456",
    "kill -l",
    "kill -l 9",
    "/usr/bin/kill -l",
    "timeout 5 kill -l",
    # other tools
    "pkill -9 -123",
    "pkill -g -123",
    "killall -9 chrome",
    "timeout 5 pkill -9 -123",
    # mentions only
    "echo 'kill -9 -123'",
    "echo \"timeout 5 kill -9 -123\"",
    "rg -n 'kill -9 -123' .",
    "git commit -m 'kill -9 -123'",
    "ledger --as kill-guard update cmx-desktop-bus#4 --status doing --evidence 'x'",
    "printf '%s' 'kill -9 -123'",
    "cat <<'EOF'\nkill -9 -123\nEOF",
    "cat <<EOF\ntimeout 5 kill -9 -123\nEOF",
    "python3 -c 'print(1)'",
    "echo kill -9 -123",  # echo args, not a kill invocation
    # unrelated
    "ls -la",
    "timeout 5 sleep 1",
    "timeout 5 killall -9 foo; echo ok",
    "kill -9 123; kill -9 -- -456",
    # review fixes: 'kill' as a substring / other program's argument is fine
    "env FOO=1 ./run --kill-after -20",
    "timeout 5 ./kill-guard -20",
    "env X=1 my-kill -30",
    "timeout 5 cat kill -20",
    "timeout 9 journalctl -u kill-guard -n 20",
    'echo "$(echo timeout 5 kill -9 -123)"',  # echo inside subst: outer check sees echo
    "echo '`timeout 5 kill -9 -123`'",
    "ps | xargs -I{} kill -9 {}",
    "ps | xargs -I{} kill -9 -- -{}",
]

OVERRIDES = {}

fails = []
for kind, cases in (("BLOCK", BLOCK), ("ALLOW", ALLOW)):
    for cmd in cases:
        want = 2 if kind == "BLOCK" else 0
        want = OVERRIDES.get(cmd, want)
        rc, err = run(cmd)
        ok = rc == want and (kind == "ALLOW" or "kill -9 --" in err)
        if not ok:
            fails.append((kind, cmd, rc, err.strip()[:200]))

# timing: 50 calls on whatever is free; report per-call ms
payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls -la"}})
t0 = time.time()
for _ in range(50):
    subprocess.run(["python3", HOOK], input=payload, capture_output=True, text=True)
ms = (time.time() - t0) / 50 * 1000

total = len(BLOCK) + len(ALLOW)
print(f"{total - len(fails)}/{total} passed; mean hook time {ms:.1f} ms/call")
for kind, cmd, rc, err in fails:
    print(f"FAIL [{kind}] rc={rc} :: {cmd!r} :: {err}")
sys.exit(1 if fails else 0)
