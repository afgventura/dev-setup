#!/usr/bin/env python3
"""PreToolUse guard: block the external kill with a negative pid and no `--`.

On this machine /usr/bin/kill (procps 4.0.4) parses `kill -9 -1575068` as
kill(-1, 9): it SIGKILLs every process of the user. The shell builtin parses
the same words as pid -1575068 (process group), which is fine. Any wrapper
that execs the program (timeout, env, sudo, ...) gets the external kill, so
those count as external. `kill -9 -- -1575068` is safe everywhere.

Protocol (same as the other guards): JSON on stdin, exit 2 with a message on
stderr blocks, exit 0 allows. Parsing failures allow, rather than break all
Bash use, except for a conservative regex fallback on obvious external forms.
"""
import json
import re
import shlex
import sys

MSG = (
    "blocked: this runs the external kill with a negative pid and no `--`, "
    "which on this machine parses as kill(-1, ...) and SIGKILLs every process "
    "of your user. Use `kill -9 -- -<pgid>` instead (note the `--`)."
)

REDIR = "\x01R"
SEPS = {";", "&", "|", "(", ")", "\n"}
SHELLS = {"bash", "sh", "zsh", "dash", "ash", "ksh", "mksh"}
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "{", "!", "time", "coproc"}

# Options that take a separate value, per wrapper. Short forms are one letter.
WRAPPER_VALUE_OPTS = {
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "env": {"-u", "--unset", "-C", "--chdir", "--block-signal"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid"},
    "nohup": set(),
    "setsid": set(),
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "sudo": {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
             "-t", "--type", "-C", "--close-from", "-T", "--command-timeout",
             "-D", "--chdir", "-r", "--role"},
    "xargs": {"-a", "--arg-file", "-d", "--delimiter", "-E", "--eof-str",
              "-I", "--replace", "-L", "--max-lines", "-l", "--max-lines",
              "-n", "--max-args", "-P", "--max-procs", "-s", "--max-chars",
              "--process-slot-var"},
    "exec": {"-a"},
}
WRAPPERS = set(WRAPPER_VALUE_OPTS)


def base_of(tok):
    return tok.rsplit("/", 1)[-1]


def consume_substitution(text, i):
    """text[i:i+2] == '$('; return index just past the matching ')'.

    Quote- and escape-aware, and recurses into nested substitutions, so a
    ')' inside quotes or a nested $(...) does not end this one early.
    """
    depth = 0
    n = len(text)
    j = i + 1
    in_single = in_double = False
    while j < n:
        c = text[j]
        if in_single:
            if c == "'":
                in_single = False
            j += 1
            continue
        if in_double:
            if c == "\\" and j + 1 < n:
                j += 2
                continue
            if c == "$" and j + 1 < n and text[j + 1] == "(":
                j = consume_substitution(text, j)
                continue
            if c == "`":
                end = text.find("`", j + 1)
                j = n if end == -1 else end + 1
                continue
            if c == '"':
                in_double = False
            j += 1
            continue
        if c == "\\":
            j += 2
            continue
        if c == "'":
            in_single = True
        elif c == '"':
            in_double = True
        elif c == "$" and j + 1 < n and text[j + 1] == "(":
            depth += 1
            j += 2
            continue
        elif c == "`":
            end = text.find("`", j + 1)
            j = n if end == -1 else end + 1
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def extract_substitutions(text):
    """Bodies of every $(...) and `...` not in single quotes, wherever they
    appear (double-quoted, in assignments, mid-word). Each is shell code of
    its own and must be checked independently of the enclosing word."""
    bodies = []
    n = len(text)
    i = 0
    in_double = False
    while i < n:
        c = text[i]
        if in_double:
            if c == "\\" and i + 1 < n:
                i += 2
                continue
            if c == "$" and i + 1 < n and text[i + 1] == "(":
                end = consume_substitution(text, i)
                bodies.append(text[i + 2:end - 1] if text[end - 1:end] == ")" else text[i + 2:end])
                i = end
                continue
            if c == "`":
                end = text.find("`", i + 1)
                if end == -1:
                    break
                bodies.append(text[i + 1:end])
                i = end + 1
                continue
            if c == '"':
                in_double = False
            i += 1
            continue
        if c == "'":
            end = text.find("'", i + 1)
            if end == -1:
                break
            i = end + 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == '"':
            in_double = True
            i += 1
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            end = consume_substitution(text, i)
            bodies.append(text[i + 2:end - 1] if text[end - 1:end] == ")" else text[i + 2:end])
            i = end
            continue
        if c == "`":
            end = text.find("`", i + 1)
            if end == -1:
                break
            bodies.append(text[i + 1:end])
            i = end + 1
            continue
        i += 1
    return bodies


def tokenize(text):
    tokens = []
    cur = []
    has = False
    i, n = 0, len(text)
    in_single = in_double = False

    def flush():
        nonlocal cur, has
        if has:
            tokens.append("".join(cur))
        cur, has = [], False

    while i < n:
        c = text[i]
        if in_single:
            if c == "'":
                in_single = False
            else:
                cur.append(c)
            i += 1
            continue
        if in_double:
            if c == '"':
                in_double = False
                i += 1
                continue
            if c == "\\" and i + 1 < n and text[i + 1] in '$`"\\\n':
                if text[i + 1] != "\n":
                    cur.append(text[i + 1])
                i += 2
                continue
            if has and c == "$" and i + 1 < n and text[i + 1] == "(":
                end = consume_substitution(text, i)
                cur.append(text[i:end])
                i = end
                continue
            cur.append(c)
            i += 1
            continue
        # unquoted
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            flush()
            tokens.append("\n")
            i += 1
        elif c == "\\":
            if i + 1 < n:
                if text[i + 1] == "\n":
                    i += 2
                    continue
                cur.append(text[i + 1])
                has = True
                i += 2
            else:
                i += 1
        elif c == "'":
            in_single = True
            has = True
            i += 1
        elif c == '"':
            in_double = True
            has = True
            i += 1
        elif c in ";&|()":
            flush()
            tokens.append(c)
            i += 1
        elif c == "`":
            if has:
                end = text.find("`", i + 1)
                if end == -1:
                    cur.append(text[i:])
                    i = n
                else:
                    cur.append(text[i:end + 1])
                    i = end + 1
            else:
                tokens.append(";")
                i += 1
        elif c == "$" and i + 1 < n and text[i + 1] == "(":
            if has:
                end = consume_substitution(text, i)
                cur.append(text[i:end])
                i = end
            else:
                tokens.append(";")
                i += 2
        elif c in "<>":
            joined = "".join(cur)
            if has and joined.isdigit():
                cur, has = [], False
            else:
                flush()
            j = i
            while j < n and text[j] in "<>":
                j += 1
            tokens.append(REDIR)
            i = j
            if i < n and text[i] == "&":
                i += 1
                while i < n and (text[i].isalnum() or text[i] == "-"):
                    i += 1
        elif c == "#" and not has:
            while i < n and text[i] != "\n":
                i += 1
        else:
            cur.append(c)
            has = True
            i += 1
    flush()
    return tokens


def segments_of(text):
    segs, cur = [], []
    for tok in tokenize(text):
        if tok in SEPS:
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        segs.append(cur)
    return segs


def clean_redirs(words):
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
            continue
        if w == REDIR:
            skip = True
            continue
        out.append(w)
    return out


def strip_prefixes(words):
    words = list(words)
    changed = True
    while changed and words:
        changed = False
        while words and (words[0] in KEYWORDS or ASSIGN.match(words[0])):
            words.pop(0)
            changed = True
    return words


def unwrap(words, wrapper):
    """Drop a wrapper token and its options; return what it execs."""
    value_opts = WRAPPER_VALUE_OPTS.get(wrapper, set())
    i, n = 1, len(words)
    while i < n:
        t = words[i]
        if wrapper in ("env", "sudo") and ASSIGN.match(t):
            i += 1
            continue
        if t == "--":
            i += 1
            break
        if t.startswith("-") and t != "-":
            if "=" in t:
                i += 1
                continue
            if t in value_opts:
                i += 2
                continue
            if not t.startswith("--"):
                letters = t[1:]
                takes_next = False
                for pos, ch in enumerate(letters):
                    if "-" + ch in value_opts:
                        takes_next = pos == len(letters) - 1
                        break
                i += 2 if takes_next else 1
                continue
            i += 1
            continue
        break
    rest = words[i:] if i < n else []
    if wrapper == "timeout" and len(rest) >= 2:
        rest = rest[1:]  # the duration
    if wrapper in ("env", "sudo"):
        while rest and ASSIGN.match(rest[0]):
            rest = rest[1:]
    return rest


def shell_c_code(words):
    """For bash/sh/zsh words, return the -c string if present."""
    i = 1
    while i < len(words):
        t = words[i]
        if t == "--":
            return None
        if t.startswith("-") and not t.startswith("--") and "c" in t[1:]:
            return words[i + 1] if i + 1 < len(words) else None
        if t == "-o":
            i += 2
            continue
        i += 1
    return None


def is_neg_var(tok):
    return bool(re.match(r"^-\$(?:\(|\{|[A-Za-z0-9_])", tok)) or tok.startswith("-$")


def is_placeholder(tok, repls):
    """tok is exactly a replacement placeholder (find {} or xargs -I{...}),
    or a negative form built from one: -{}, -%, -{pid}, -x%s ...
    A bare placeholder is a positive pid; a leading '-' makes it a
    negative pid, dangerous only for the external kill."""
    bare = ("{}",) + tuple(repls)
    if tok in bare:
        return True
    if tok.startswith("-") and tok[1:] in bare:
        return True
    if tok.startswith("-") and any(r and r in tok[1:] for r in bare):
        return True
    return False


def kill_blocks(words, external, repls=()):
    """words[0] is kill (plain or path). True if it must be blocked."""
    name = words[0]
    if "/" in name:
        external = True
    args = []
    for a in words[1:]:
        if a in ("{", "}"):
            continue
        if is_placeholder(a, repls) and not a.startswith("-"):
            args.append(a)  # bare positive placeholder pid
        elif is_placeholder(a, repls):
            args.append(a)  # negative placeholder pid: external-only danger
        else:
            args.append(a)
    if not args:
        return False
    if args[0] in ("-l", "--list", "-h", "--help", "--version"):
        return False
    if len(args) == 1 and args[0] == "-1":
        return True  # `kill -1` alone: pid -1, everything

    pids = []  # (token, after --)
    signal_seen = False
    ddash = False
    i = 0
    while i < len(args):
        a = args[i]
        if ddash:
            pids.append((a, True))
            i += 1
            continue
        if a == "--":
            ddash = True
            i += 1
            continue
        if not signal_seen and not pids:
            if a in ("-s", "-n", "--signal"):
                signal_seen = True
                i += 2
                continue
            if re.fullmatch(r"-[0-9]+", a):
                if int(a[1:]) <= 64:
                    signal_seen = True  # -9, -1 (HUP before plain pids), ...
                    i += 1
                    continue
                pids.append((a, False))  # too big for a signal: a pid
                i += 1
                continue
            if re.fullmatch(r"-[A-Za-z]+", a):
                signal_seen = True  # -KILL, -TERM, -SIGTERM, ...
                i += 1
                continue
        pids.append((a, False))
        i += 1

    for tok, after_ddash in pids:
        if is_placeholder(tok, repls):
            if tok.startswith("-") and external and not after_ddash:
                return True
            continue
        if tok == "-1":
            return True  # pid -1 (everything), builtin or external, -- or not
        m = re.fullmatch(r"-(\d+)", tok)
        if m:
            if int(m.group(1)) > 1 and external and not after_ddash:
                return True
            continue
        if re.match(r"^-\d", tok):
            digits = int(re.match(r"^-(\d+)", tok).group(1))
            if digits > 1 and external and not after_ddash:
                return True
            continue
        if is_neg_var(tok) and external and not after_ddash:
            return True
    return False


def xargs_repls(words):
    """xargs replacement strings from -I repl / -Irepl / --replace[=repl]."""
    repls = []
    i = 0
    while i < len(words):
        t = words[i]
        if t in ("-I", "--replace") and i + 1 < len(words):
            repls.append(words[i + 1])
            i += 2
            continue
        if t.startswith("--replace="):
            repls.append(t.split("=", 1)[1])
        elif t.startswith("-I") and len(t) > 2 and not t.startswith("--"):
            repls.append(t[2:])
        i += 1
    return tuple(repls)


def check_segment(words, depth, force_external=False, repls=()):
    words = clean_redirs(words)
    words = strip_prefixes(words)
    if not words:
        return False
    builtin_forced = False
    if words[0] in ("command", "builtin"):
        rest = words[1:]
        j = 0
        while j < len(rest) and rest[j].startswith("-") and rest[j] != "-":
            j += 1
        words = rest[j:]
        builtin_forced = True
        words = strip_prefixes(words)
        if not words:
            return False

    external = force_external
    while words:
        b = base_of(words[0])
        if ASSIGN.match(words[0]):
            words = words[1:]
            continue
        if words[0] == "exec" or b in WRAPPERS:
            if b == "xargs":
                repls = repls + xargs_repls(words)
            external = True
            words = unwrap(words, b)
            continue
        break
    if not words:
        return False

    b = base_of(words[0])
    if b in SHELLS:
        code = shell_c_code(words)
        return check_code(code, depth + 1) if code else False
    if b == "eval":
        return check_code(" ".join(words[1:]), depth + 1) if len(words) > 1 else False
    if b in ("find", "fdfind", "fd"):
        return find_exec_blocks(words, depth)
    if b == "kill":
        if builtin_forced and "/" not in words[0]:
            external = False
        return kill_blocks(words, external, repls)
    # A shell -c or another kill hiding behind a plain first command is
    # handled when the segment is split; wrappers above unwrap the rest.
    return False


def find_exec_blocks(words, depth):
    i = 0
    while i < len(words):
        if words[i] in ("-exec", "-execdir", "-exec-batch", "--exec",
                        "--exec-batch", "-x", "-X"):
            payload = []
            j = i + 1
            while j < len(words) and words[j] not in (";", "+", "}"):
                payload.append(words[j])
                j += 1
            if len(payload) == 1 and " " in payload[0]:
                if check_code(payload[0], depth + 1):
                    return True
            elif payload and check_segment(payload, depth + 1, force_external=True):
                return True
            i = j
            continue
        i += 1
    return False


def heredoc_shell_recipient(prefix):
    segs = segments_of(prefix)
    if not segs:
        return False
    words = strip_prefixes(clean_redirs(segs[-1]))
    while words and ASSIGN.match(words[0]):
        words = words[1:]
    while words and (words[0] == "exec" or base_of(words[0]) in WRAPPERS):
        words = unwrap(words, base_of(words[0]))
        words = strip_prefixes(words)
    return bool(words) and base_of(words[0]) in SHELLS


def strip_heredocs(text, depth):
    """Return (text_without_non_shell_heredoc_bodies, blocked)."""
    for _ in range(50):
        m = re.search(r"<<(?![<])-?[ \t]*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text)
        if not m:
            break
        delim = m.group(1)
        line_end = text.find("\n", m.end())
        if line_end == -1:
            break
        close = re.search(r"\n[ \t]*" + re.escape(delim) + r"(?=[ \t]*(?:\n|$))",
                          text[line_end:])
        if not close:
            break
        body_start = line_end + 1
        body_end = line_end + close.start()
        body = text[body_start:body_end]
        seg_start = max(text.rfind(c, 0, m.start()) for c in ";&|\n(") + 1
        if heredoc_shell_recipient(text[seg_start:m.start()]):
            if check_code(body, depth + 1):
                return text, True
        end = line_end + close.end()
        text = text[:m.start()] + text[end:]
    return text, False


# Fallback only, used when real parsing raised. "kill" must be a whole
# command word (start of a command, after a wrapper, or a path ending in
# /kill), never a substring of another word or an option like --kill-after.
FALLBACK_RE = re.compile(
    r"(?:(?<=^)|(?<=[;&|(\n])|(?<=\s)"
    r"(?:(?:timeout|env|nice|ionice|nohup|setsid|stdbuf|sudo|xargs|exec)\b"
    r"[^;&|\n()]*?)?"
    r"(?:/[\w.\-]+/kill|kill))"
    r"(?P<mid>[^;&|\n()]*?)"
    r"(?P<pid>-\d{2,}|-\$)"
)


def fallback_blocks(text):
    dequoted = re.sub(r"'[^']*'|\"[^\"]*\"", "", text)
    for m in FALLBACK_RE.finditer(dequoted):
        if "--" in m.group("mid"):
            continue
        pid = m.group("pid")
        if pid in ("-1",):
            continue
        return True
    return False


def check_code(text, depth=0):
    if depth > 5 or not text:
        return False
    try:
        text, blocked = strip_heredocs(text, depth)
        if blocked:
            return True
        for seg in segments_of(text):
            if check_segment(seg, depth):
                return True
        # Every $(...) / `...` body is code of its own, wherever it appears.
        for body in extract_substitutions(text):
            if body.strip() and check_code(body, depth + 1):
                return True
        return False
    except Exception:
        try:
            return fallback_blocks(text)
        except Exception:
            return False


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    cmd = data.get("tool_input", {}).get("command", "")
    if isinstance(cmd, list):
        cmd = " ".join(shlex.quote(str(c)) for c in cmd)
    if not isinstance(cmd, str) or "kill" not in cmd.lower():
        return 0
    if check_code(cmd):
        print(MSG, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
