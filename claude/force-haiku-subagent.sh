#!/usr/bin/env bash
# PreToolUse hook for the Agent tool: every subagent runs on Haiku.
# CLAUDE_CODE_SUBAGENT_MODEL does not override a model set in the call, and a
# "fork" subagent inherits the main model. 2026-10-13: 981 of 1241 subagent
# transcripts ran on Sonnet and depleted the weekly limit.
# Rewrites the model to haiku. Blocks (exit 2) a fork, which cannot be rewritten.
input=$(cat)
printf '%s' "$input" | python3 -I -c '
import json, sys
i = json.load(sys.stdin).get("tool_input", {})
if i.get("subagent_type") == "fork":
    sys.stderr.write("Blocked: a fork subagent runs on the main model. Use a fresh subagent with model haiku.\n")
    sys.exit(2)
i["model"] = "haiku"
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": i}}))
'
