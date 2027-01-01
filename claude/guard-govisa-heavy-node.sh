#!/usr/bin/env bash
# PreToolUse hook (Claude Code and Codex share the JSON-on-stdin, exit-2-blocks
# protocol) for the shell tool: refuse the whole-repo TypeScript check and other
# laptop-melting node runs in the GoVisa checkout.
#
# Why: tsc --noEmit over govisa is single-threaded, holds a multi-GB heap and
# pins one core near 100% for minutes (Activity Monitor: a bare `node` at ~92%
# CPU is tsc). scripts/jest-gate.mjs runs the full ~460-suite suite and spawns a
# worker per core on top of that. Together, on a laptop also running other
# agent sessions, the machine becomes unusable.
#
# Still allowed on purpose: targeted jest (npx jest <path>) and eslint on changed
# files — the cheapest credible evidence.
#
# Escape hatch: include GOVISA_ALLOW_HEAVY=1 in the command.
# Scoped to govisa; other checkouts on this machine are untouched.
# Twin of pi/extensions/guard-govisa-heavy-node.ts — keep the two in step.
payload=$(python3 -c '
import json, re, sys
d = json.load(sys.stdin)
c = d.get("tool_input", {}).get("command", "")
# Codex passes the argv list (["bash","-lc","..."]); Claude Code the string
c = " ".join(c) if isinstance(c, list) else c
# Codex wraps the command in a shell: ["bash","-lc","<cmd>"]. Unwrap it, or the
# command-start anchor in the patterns below never matches the real command.
c = re.sub(r"^(?:/bin/)?(?:bash|sh|zsh)\s+(?:-lc|-c)\s+", "", c)
cwd = d.get("cwd", "") or ""
# Only the code is inspected: heredoc bodies and quoted strings are dropped,
# so a literal "tsc" in a commit message or in a file being written is fine.
c = re.sub(r"<<-?\s*[\x27\"]?(\w+)[\x27\"]?[^\n]*\n.*?\n\1(?=\n|$)", "", c, flags=re.S)
c = re.sub(r"\x27[^\x27]*\x27|\"[^\"]*\"", "", c)
print(cwd + "\n" + c)' 2>/dev/null) || exit 0
[ -n "$payload" ] || exit 0
# cwd never contains a newline, so split on the first one. (A NUL separator does
# not work: bash command substitution silently drops NUL bytes.)
cwd=${payload%%$'\n'*}
cmd=${payload#*$'\n'}
[ -n "$cmd" ] || exit 0

case "$cwd$cmd" in
  *Workspace/govisa*) ;;
  *) exit 0 ;;
esac
case "$cmd" in
  *GOVISA_ALLOW_HEAVY*) exit 0 ;;
esac

# NOTE the narrow left anchor: NOT a bare space, or `rg -n tsc src/` would look
# like a command invocation.
TSC='(^|[;&|(])[[:space:]]*(npx[[:space:]]+|npm[[:space:]]+(exec|x)[[:space:]]+|pnpm[[:space:]]+(exec[[:space:]]+)?|yarn[[:space:]]+(exec[[:space:]]+)?|bunx[[:space:]]+|bun[[:space:]]+x[[:space:]]+)?(\./)?(node_modules/\.bin/)?tsc([[:space:]]|$)'

if printf '%s' "$cmd" | grep -Eq 'typecheck-gate(\.mjs)?' || printf '%s' "$cmd" | grep -Eq "$TSC"; then
  echo "blocked: a whole-repo tsc in govisa pins a core at ~100% for minutes and holds a multi-GB heap (this is the \`node\` at ~92% CPU). Don't run it here. Lint the changed files instead (\`npx eslint <files>\` from apps/web), run targeted tests (\`npx jest <path> --ci\`), or let CI do the typecheck. Override deliberately with GOVISA_ALLOW_HEAVY=1." >&2
  exit 2
fi
if printf '%s' "$cmd" | grep -Eq 'jest-gate(\.mjs)?'; then
  echo "blocked: scripts/jest-gate.mjs runs all ~460 suites and spawns a worker per core. Run a targeted file instead: \`npx jest <path> --ci\`. Override with GOVISA_ALLOW_HEAVY=1." >&2
  exit 2
fi
if printf '%s' "$cmd" | grep -Eq '(^|[;&|(])[[:space:]]*(npx[[:space:]]+|pnpm[[:space:]]+(exec[[:space:]]+)?|yarn[[:space:]]+|bunx[[:space:]]+)?next[[:space:]]+build([[:space:]]|$)'; then
  echo "blocked: \`next build\` in govisa is a multi-minute full compile and is never run locally here (deploys go through GitHub Actions). Override with GOVISA_ALLOW_HEAVY=1." >&2
  exit 2
fi
exit 0
