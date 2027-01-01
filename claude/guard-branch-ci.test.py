#!/usr/bin/env python3
import json, os, subprocess as sp, sys
G = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-branch-ci.py")
BLOCK = ["gh workflow run \"Check: Web rules\" --ref fix/x", "gh workflow run main-typecheck.yml --ref fix/x", "gh workflow run main-typecheck.yml -R afgventura/haloai --ref \"$B\"", "gh workflow run \"Main Typecheck\" --ref=feat/y",
         "gh workflow run 349199784 -r fix/x", "cd a && gh workflow run test-ws-elixir.yml --ref fix/x && echo ok", "gh workflow run test.yml \\\n  --ref fix/x", "gh workflow run \"Test: Web\" --ref fix/x",
         "gh api -X POST repos/a/b/actions/workflows/main-typecheck.yml/dispatches -f ref=fix/x", "gh workflow run pdf-ci.yml --ref $(git branch --show-current)"]
ALLOW = ["gh workflow run main-typecheck.yml --ref main", "gh workflow run test-walex.yml", "gh workflow run test.yml --ref candidate", "gh workflow run deploy-gke-ws.yml --ref main",
         "gh workflow run deploy-x.yml --ref fix/x", "gh run list --workflow main-typecheck.yml --branch fix/x", "gh run view 1 --log", "rg -n \"gh workflow run\" docs", "git push origin fix/x",
         "cat <<EOF\ngh workflow run test.yml --ref fix/x\nEOF", "pnpm train run --sha abc", "gh api repos/a/b/actions/workflows/main-typecheck.yml/runs"]
bad = 0
for want, cases in ((2, BLOCK), (0, ALLOW)):
    for c in cases:
        r = sp.run([sys.executable, G], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": c}}), text=True, capture_output=True).returncode
        if r != want: bad += 1; print("wrong:", repr(c), r)
print(len(BLOCK) + len(ALLOW), "cases,", bad, "wrong"); sys.exit(bool(bad))
