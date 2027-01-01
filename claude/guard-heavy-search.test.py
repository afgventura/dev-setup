#!/usr/bin/env python3
"""Test of guard-heavy-search.py. Run: python3 claude/guard-heavy-search.test.py"""
import json, os, subprocess, sys, tempfile

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-heavy-search.py")
d = tempfile.mkdtemp()
for name, mb in (("big.jsonl", 200), ("mid.log", 20), ("small.log", 1)):
    with open(os.path.join(d, name), "wb") as f:
        f.truncate(mb * 1024 * 1024)
BLOCK = [
    "grep -n foo big.jsonl",
    "command grep -oE '[^\"]{0,500}#39147[^\"]{0,900}' mid.log | tail -4",
    "ls; grep -oE 'a{0,900}' big.jsonl | head",
    "rg foo " + d + "/big.jsonl",
    "L=big.jsonl; grep foo $L",
    "L=" + d + "/big.jsonl\ngrep foo \"${L}\"",
    "x=$(grep -c foo big.jsonl)",
    "grep foo *.jsonl",
    "grep foo < big.jsonl",
    "timeout 3600 grep foo big.jsonl",
    "timeout 10m grep foo big.jsonl",
    "for i in 1 2; do grep foo big.jsonl; done",
    "python3 -I -c \"\nimport glob\nfor p in glob.glob('/x/**/a.json', recursive=True): print(p)\"",
    "python3 - <<'E'\nimport os\nfor a in os.walk('.'): pass\nE",
    "cd /tmp && /usr/bin/python3 -c 'from pathlib import Path; list(Path(\".\").rglob(\"*\"))'",
    "timeout 900 python3 - <<E\nimport os\nos.walk('.')\nE",
]
ALLOW = [
    "timeout 60 grep -n foo big.jsonl",
    "command timeout -k 5 60 grep -oE 'a{0,500}' big.jsonl",
    "grep -n foo mid.log",
    "grep -oE 'a{0,500}' small.log",
    "grep -oE '[0-9a-f]{8}' mid.log",
    "git log | grep foo",
    "tail -100 big.jsonl | grep foo",
    "git commit -m 'grep foo big.jsonl'",
    "timeout 60 python3 -I -c \"import glob; glob.glob('**/x', recursive=True)\"",
    "timeout 50 python3 - <<'E'\nimport os\nos.walk('.')\nE",
    "python3 - <<'E'\nimport json\nprint(1)\nE\necho 'os.walk('",
    "python3 script.py",
    "cat > x.py <<'E'\nimport os\nos.walk('.')\nE",
    "rg -n 'os.walk\\(' src",
    "",
]
bad = 0
for want, commands in ((2, BLOCK), (0, ALLOW)):
    for c in commands:
        j = json.dumps({"tool_name": "Bash", "cwd": d, "tool_input": {"command": c}})
        got = subprocess.run([sys.executable, GUARD], input=j, text=True, capture_output=True)
        if got.returncode != want:
            bad += 1
            print("WRONG", got.returncode, repr(c), got.stderr[:200])
print(f"{len(BLOCK) + len(ALLOW)} cases, {bad} wrong")
sys.exit(bool(bad))
