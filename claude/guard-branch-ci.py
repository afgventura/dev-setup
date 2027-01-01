#!/usr/bin/env python3
"""PreToolUse hook (Bash, Monitor): no CI on a feature branch.

Owner rule (Gery, 1 Jan 2027). Do not change or remove this guard without a
direct order from Gery in your own session.

Blocks a start of a CI workflow on a ref other than main, candidate or release:
gh workflow run <ci> --ref <branch>, and gh api .../workflows/<ci>/dispatches
with such a ref. Branches from before the rule still have the old workflow
files, so the refusal inside the workflow does not stop them.
Exit 2 = block the call and hand the message back to the model.
"""
import json
import re
import sys

ALLOWED = {"main", "candidate", "release"}
CI = re.compile(r"(^|/)(test([.-][\w.-]*)?|[\w-]+-ci|[\w-]*typecheck[\w-]*|[\w-]*lint[\w-]*|[\w-]*scan[\w-]*)(\.ya?ml)?$|^(test|check): |typecheck|349199784| ci$", re.I)
HEREDOC = re.compile(r"<<-?\s*[\x27\"]?(\w+)[\x27\"]?[^\n]*\n.*?\n\1(?=\n|$)", re.S)
RUN = re.compile(r"\bgh\s+workflow\s+run\b([^\n;&|]*)")
API = re.compile(r"\bgh\s+api\b[^\n;|]*workflows/([^/\s\"\x27]+)/dispatches([^\n;]*)")
REF = re.compile(r"(?:--ref[=\s]+|-r[=\s]*|\bref=|\"ref\"\s*:\s*)[\"\x27]?([^\s\"\x27,}]+)")
WORD = re.compile(r"\"([^\"]*)\"|\x27([^\x27]*)\x27|(\S+)")


def bad_ref(text):
    found = REF.search(text)
    return found and found[1].replace("refs/heads/", "") not in ALLOWED


def hit(cmd):
    cmd = HEREDOC.sub("", cmd).replace("\\\n", " ")
    for m in RUN.finditer(cmd):
        words = [a or b or c for a, b, c in WORD.findall(m[1])]
        if any(CI.search(w) for w in words if not w.startswith("-")) and bad_ref(m[1]):
            return m[0].strip()
    for m in API.finditer(cmd):
        if CI.search(m[1]) and bad_ref(m[0]):
            return m[0].strip()
    return None


def main():
    ti = json.load(sys.stdin).get("tool_input", {}) or {}
    cmd = ti.get("command") or ti.get("cmd") or ""
    found = hit(" ".join(cmd) if isinstance(cmd, list) else str(cmd))
    if found:
        print(
            f"blocked: CI does not run on a feature branch ({found[:160]!r}). This is a rule of the owner (Gery). "
            "Do not run it in another form and do not change this guard. Run the commit hooks and the targeted "
            "checks, merge to main, and the candidate train tests the commit. ci-autofix repairs a red round.",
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
