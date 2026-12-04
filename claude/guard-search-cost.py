#!/usr/bin/env python3
import json
import os
import sys
import time

TIMING_DIR = "/tmp/claude-search-timing"
MAX_SECONDS = float(os.environ.get("CLAUDE_SEARCH_MAX_SECONDS", "5"))
MAX_LINES = int(os.environ.get("CLAUDE_SEARCH_MAX_LINES", "300"))
MAX_BYTES = int(os.environ.get("CLAUDE_SEARCH_MAX_BYTES", "40000"))


def output_text(response):
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        parts = [response.get(k) for k in ("stdout", "stderr", "content", "output")]
        text = "\n".join(p for p in parts if isinstance(p, str))
        if not text and isinstance(response.get("filenames"), list):
            text = "\n".join(map(str, response["filenames"]))
        return text
    return json.dumps(response) if response is not None else ""


def main():
    data = json.load(sys.stdin)
    tool_use_id = data.get("tool_use_id")
    if not tool_use_id:
        sys.exit(0)
    stamp = os.path.join(TIMING_DIR, tool_use_id)
    if not os.path.exists(stamp):
        sys.exit(0)
    try:
        with open(stamp) as f:
            elapsed = time.time() - float(f.read().strip())
    except (OSError, ValueError):
        elapsed = 0.0
    try:
        os.remove(stamp)
    except OSError:
        pass
    response = data.get("tool_response")
    backgrounded = isinstance(response, dict) and bool(response.get("backgroundTaskId") or response.get("backgroundedByUser"))
    text = output_text(response)
    lines = text.count("\n")
    size = len(text.encode("utf-8", "ignore"))
    problems = []
    if elapsed > MAX_SECONDS:
        problems.append(f"took {elapsed:.1f}s (limit {MAX_SECONDS:.0f}s)")
    if backgrounded:
        problems.append("was moved to the background")
    if lines > MAX_LINES:
        problems.append(f"returned {lines} lines (limit {MAX_LINES})")
    elif size > MAX_BYTES:
        problems.append(f"returned {size} bytes (limit {MAX_BYTES})")
    if problems:
        print(
            "search cost warning: this search " + ", ".join(problems) + ". "
            "Narrow the next search: name the owning folder or file, add -g/-t filters, "
            "use -l or -c to list matches before you read them, or pipe through head. "
            "Do not repeat this search wider.",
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
