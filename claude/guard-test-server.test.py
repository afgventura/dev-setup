#!/usr/bin/env python3
import json
import os
import subprocess
import sys

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-test-server.py")
ROOT = "/home/gery/Workspace/haloai-x"
WEB = ROOT + "/apps/web"
BLOCK = [
    (ROOT, "node .output/server/index.mjs"), (ROOT, "PORT=1 nohup node --max-old-space-size=4096 .output/server/index.mjs &"),
    (ROOT, "pnpm start"), (ROOT, "pnpm --filter web dev"), (ROOT, "pnpm -F web run start:prod"), (ROOT, "npm run dev"),
    (ROOT, "npx next dev -p 3000"), (ROOT, "vite preview"), (ROOT, "timeout 60 pnpm preview"), (ROOT, "bash -lc 'pnpm dev'"),
    (ROOT, "setsid bun .output/server/index.mjs"), (ROOT, "yarn start"),
    (WEB, "pnpm build"), (WEB, "vite build"), (WEB, "pnpm exec vite build"), (WEB, "pnpm run build:render"),
    (ROOT, "cd apps/web && pnpm build"), (ROOT, "pnpm --filter web build"), (ROOT, "pnpm -C apps/web build"),
    (ROOT, "pnpm --filter=@haloai/web run build"), (ROOT, "cd apps/web && NODE_OPTIONS=--max-old-space-size=8000 nice -n 10 pnpm build 2>&1 | tail"),
    (ROOT, "docker build -f apps/web/Dockerfile ."),
]
ALLOW = [
    (ROOT, "pnpm build"), (ROOT, "cd apps/pdf && pnpm build"), (WEB, "vite build --config x.config.mjs"),
    (WEB, "pnpm exec vite build --config=.artifacts/a/a.config.mjs"), (WEB, "pnpm build:pubsub-cdc-worker"),
    (WEB, "git commit -m 'pnpm build'"), (WEB, "rg -n 'vite build' src"), (WEB, "pnpm script:run scripts/start.ts"),
    (ROOT, "pnpm -s check:sql-plan -- --pr 1"), (ROOT, "pnpm train status"), (ROOT, "pnpm install"), (ROOT, "pnpm add vite"),
    (ROOT, "cat <<EOF\npnpm dev\nEOF"), (ROOT, "bash start.sh"), (ROOT, "docker start x"), (WEB, "pnpm generate:route-tree"), (WEB, ""),
]
bad = 0
for want, cases in ((2, BLOCK), (0, ALLOW)):
    for cwd, command in cases:
        data = json.dumps({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}})
        got = subprocess.run([sys.executable, GUARD], input=data, text=True, capture_output=True).returncode
        if got != want:
            bad += 1
            print("WRONG", got, repr(command), cwd)
print(f"{len(BLOCK) + len(ALLOW)} cases, {bad} wrong")
sys.exit(bool(bad))
