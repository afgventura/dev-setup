#!/usr/bin/env python3
"""guard-all.py must give the same answer as the separate guards. Run after you change any guard."""
import json, os, subprocess as sp, sys, time
from concurrent.futures import ThreadPoolExecutor

T = os.path.dirname(os.path.abspath(__file__)) + "/"
OLD = ["guard-typecheck.py", "guard-vite-dev.py", "guard-test-server.py", "guard-kill.py", "guard-openscale-vitest.py", "guard-go.py", "guard-heavy-search.py", "guard-branch-ci.py",
       "guard-govisa-heavy-node.sh", "guard-search.sh", "guard-wide-search.py"]
MAX_MS = 300
COMMANDS = ['grep -r foo .','grep -rn foo src','ls; grep --recursive x .','grep foo a.txt','find . -name x','find . -maxdepth 1 -name x','find . -maxdepth 1; find /','echo "find . -name"','git commit -m "grep -r"','rm -rf ~','rm -rf /home/gery/.config','rm -rf ~/Workspace/x/y','sudo rm -r $HOME/Workspace','rm -rf "/home/gery/.pi/"','fd -H x /home/gery -d 7','rg foo ~/Workspace','du -sh ~','du ~','ls -R ~','ls ~','vite','pnpm dev','pnpm -F web dev','vite build','HALOAI_ALLOW_VITE_DEV=1 vite','scripts/generate-routes.sh HALOAI_ALLOW_VITE_DEV=1','npx tsc --noEmit','cd ~/Workspace/govisa && npx tsc --noEmit','cd ~/Workspace/govisa && GOVISA_ALLOW_HEAVY=1 npx tsc','cd ~/Workspace/govisa\nnext build','cd ~/Workspace/govisa && node scripts/jest-gate.mjs','cd ~/Workspace/govisa && rg -n tsc src/','cat <<EOF\nfind . -name x\nEOF','cat <<\'EOF\' > f\nrm -rf ~\nEOF\nls','kill -9 -123','timeout 5 kill -9 -123','kill -9 -- -123','ls\n\ngrep\n-r x','find\n. -name x','', 'vite;','bash -lc "npx tsc"']
COMMANDS += ["cd apps/web && pnpm build", "pnpm --filter web build", "vite build --config a.mjs"]
COMMANDS += ["node .output/server/index.mjs", "pnpm start", "vite preview", "next start", "pnpm build"]
COMMANDS += ['go vet ./...', 'go build ./...', 'cd apps/core-go && go vet ./internal/x', 'go -C apps/core-go build ./cmd/api', 'GOFLAGS=-mod=mod go build -o /tmp/x .', 'timeout 600 go vet ./...', '/usr/local/go/bin/go build .', 'bash -lc "cd x && go build ./..."', 'env GOOS=linux go build', 'nice -n 10 go vet ./...', 'ls; go build 2>&1 | tail -5', 'go tool vet x.go', 'for p in a b; do go vet ./$p; done', 'time go build ./...', 'out=$(go build ./... 2>&1)', 'go test ./internal/x', 'go test -run TestBuild ./x', 'go list ./...', 'rg -n "go build" .', 'echo go build', 'git commit -m "stop go vet"', 'cat <<EOF\ngo build\nEOF', 'gofmt -l .', 'go run ./cmd/x build', 'ssh host go build', 'cat go/build.go', 'go mod tidy', 'go env', 'go version']

COMMANDS += ["gh workflow run main-typecheck.yml --ref fix/x", "gh workflow run main-typecheck.yml --ref main", "gh run list --branch fix/x"]


def run(name, j):
    p = sp.run([T + name], input=j, text=True, capture_output=True)
    return p.stderr.strip() if p.returncode == 2 else ""


def case(x):
    j = json.dumps({"tool_name": "Bash", "cwd": x[1], "tool_input": {"command": x[0]}})
    return x[0], "\n".join(m for m in (run(n, j) for n in OLD) if m), run("guard-all.py", j)


home = os.path.expanduser("~/Workspace/")
with ThreadPoolExecutor(6) as ex:
    results = list(ex.map(case, [(c, home + r) for c in COMMANDS for r in ("haloai-1", "govisa")]))
different = [r[0] for r in results if r[1] != r[2]]
ok = json.dumps({"tool_name": "Bash", "cwd": home, "tool_input": {"command": "git status"}})
times = []
for _ in range(7):
    t = time.time(); run("guard-all.py", ok); times.append((time.time() - t) * 1000)
ms = sorted(times)[3]
print(f"{len(results)} cases, {sum(bool(r[1]) for r in results)} blocked, {len(different)} different, {ms:.0f} ms per command (limit {MAX_MS})")
for c in different: print("different:", repr(c))
sys.exit(bool(different) or ms > MAX_MS)
