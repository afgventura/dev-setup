#!/usr/bin/env python3
import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DB_PATH = Path(os.environ.get("LEDGER_DB", Path.home() / ".local/share/agent-ledger/ledger.db"))
HTML_PATH = Path(__file__).resolve().with_name("dashboard.html")
WEB_DIR = Path(os.environ.get("LEDGER_WEB_DIR", Path(__file__).resolve().parent.parent / "web"))
STALE_HOURS = float(os.environ.get("LEDGER_STALE_HOURS", "2"))
OWNER = os.environ.get("LEDGER_OWNER", "gery")

TASK_STATUSES = ["todo", "assigned", "doing", "review", "blocked", "done", "dropped"]
OPEN_TASK = {"todo", "assigned", "doing", "review", "blocked"}
PROJECT_CLOSED = {"done", "abandoned"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, repo TEXT, goal TEXT,
  status TEXT NOT NULL DEFAULT 'active', delegate INTEGER NOT NULL DEFAULT 1,
  owner TEXT, doc TEXT, created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), seq INTEGER NOT NULL,
  title TEXT NOT NULL, done_when TEXT, status TEXT NOT NULL DEFAULT 'todo', assignee TEXT,
  depends TEXT, evidence TEXT, followup TEXT, question TEXT, answer TEXT,
  created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, project TEXT NOT NULL, task TEXT,
  actor TEXT NOT NULL, kind TEXT NOT NULL, text TEXT);
CREATE INDEX IF NOT EXISTS events_project ON events(project, id);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project, seq);
CREATE TABLE IF NOT EXISTS nudges (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, project TEXT NOT NULL, to_addr TEXT,
  fingerprint TEXT, text TEXT, by TEXT, acked_ts TEXT, ack_note TEXT);
CREATE INDEX IF NOT EXISTS nudges_project ON nudges(project, id);
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY, cwd TEXT, pane TEXT, tmux TEXT, pid INTEGER, pid_start TEXT,
  state TEXT, state_ts TEXT, detail TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS timers (
  session_id TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL, next_at TEXT, cron TEXT,
  recurring INTEGER, prompt TEXT, created TEXT NOT NULL, PRIMARY KEY (session_id, key));
"""

PROJECT_COLUMNS = {
    "manager": "TEXT", "manager_kind": "TEXT", "manager_session": "TEXT", "manager_pane": "TEXT",
    "manager_tmux": "TEXT", "manager_pid": "INTEGER", "manager_start": "TEXT", "manager_cwd": "TEXT",
    "manager_seen": "TEXT",
}
NUDGE_COOLDOWN_MIN = float(os.environ.get("LEDGER_NUDGE_COOLDOWN_MIN", "60"))
NUDGE_ESCALATE_AFTER = int(os.environ.get("LEDGER_NUDGE_ESCALATE_AFTER", "3"))
TIMER_GRACE_MIN = float(os.environ.get("LEDGER_TIMER_GRACE_MIN", "10"))
WAITING_DIR = Path.home() / ".local/share/agent-ledger/waiting"


def proc_start(pid: int):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def session_identity() -> dict:
    pid = os.environ.get("CLAUDE_PID")
    kind = "claude" if os.environ.get("CLAUDE_CODE_SESSION_ID") else ("codex" if os.environ.get("CODEX_HOME") or os.environ.get("ORCHESTRATOR_ID") else "shell")
    tmux = os.environ.get("TMUX", "")
    return {
        "manager_kind": kind,
        "manager_session": os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("ORCHESTRATOR_ID"),
        "manager_pane": os.environ.get("TMUX_PANE"),
        "manager_tmux": tmux.split(",")[0] if tmux else None,
        "manager_pid": int(pid) if pid and pid.isdigit() else None,
        "manager_start": proc_start(int(pid)) if pid and pid.isdigit() else None,
        "manager_cwd": os.getcwd(),
    }


def manager_alive(p) -> str:
    pid = p["manager_pid"]
    if not pid:
        return "unknown"
    start = proc_start(pid)
    if start is None or (p["manager_start"] and start != p["manager_start"]):
        return "dead"
    return "alive"


def is_manager_session(p) -> bool:
    sid = session_identity()["manager_session"]
    return bool(sid and sid == p["manager_session"])


class LedgerError(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def age_hours(ts: str) -> float:
    return (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(ts)).total_seconds() / 3600


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    # WAL + NORMAL: commit without fsync (durable on app crash; only an OS crash can lose the last commits).
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(projects)")}
    for col, typ in PROJECT_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE projects ADD COLUMN {col} {typ}")
    return conn


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "project"


def log(conn, project, task, actor, kind, text):
    conn.execute(
        "INSERT INTO events (ts, project, task, actor, kind, text) VALUES (?,?,?,?,?,?)",
        (now(), project, task, actor, kind, text),
    )
    conn.execute("UPDATE projects SET updated=? WHERE id=?", (now(), project))
    p = conn.execute("SELECT * FROM projects WHERE id=?", (project,)).fetchone()
    if p and is_manager_session(p) and kind not in ("nudge",):
        conn.execute("UPDATE projects SET manager_seen=? WHERE id=?", (now(), project))
        if is_main(actor):
            conn.execute("UPDATE nudges SET acked_ts=?, ack_note=COALESCE(ack_note, ?) WHERE project=? AND acked_ts IS NULL",
                         (now(), f"implicit: manager wrote {kind}", project))


def get_project(conn, pid):
    row = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not row:
        raise LedgerError(f"project '{pid}' does not exist. Run `ledger list` to see projects.")
    return row


def get_task(conn, tid):
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not row:
        raise LedgerError(f"task '{tid}' does not exist. Run `ledger show <project>` to see tasks.")
    return row


def is_main(actor: str) -> bool:
    return actor in ("main", OWNER)


def project_tasks(conn, pid):
    return [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE project=? ORDER BY seq", (pid,))]


def last_event(conn, pid, tid=None):
    if tid:
        row = conn.execute("SELECT ts FROM events WHERE task=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    else:
        row = conn.execute("SELECT ts FROM events WHERE project=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
    return row["ts"] if row else None


def audit(conn, project) -> list:
    pid = project["id"]
    issues = []
    if project["status"] in PROJECT_CLOSED:
        return issues
    tasks = project_tasks(conn, pid)
    if not tasks:
        issues.append({"task": None, "kind": "no_tasks", "text": "Project has no tasks. Write the task list."})
    for t in tasks:
        if t["question"] and t["answer"]:
            issues.append({"task": t["id"], "kind": "answer_unread", "text": f"Owner answered: {t['answer']}. Act on it, then clear the question."})
        if t["followup"] and not followup_not_due(t["followup"]):
            issues.append({"task": t["id"], "kind": "followup_open", "text": f"Follow-up open: {t['followup']}"})
        if t["status"] not in OPEN_TASK:
            continue
        if project["delegate"] and t["status"] in ("todo",) and not t["assignee"]:
            deps_open = [d for d in (t["depends"] or "").split(",") if d and get_task(conn, d)["status"] in OPEN_TASK]
            if not deps_open:
                issues.append({"task": t["id"], "kind": "not_delegated", "text": "Ready task has no subagent."})
        if project["delegate"] and t["assignee"] and is_main(t["assignee"]):
            issues.append({"task": t["id"], "kind": "main_owns_task", "text": "Main agent owns a task in a delegate project."})
        if t["status"] in ("assigned", "doing"):
            last = last_event(conn, pid, t["id"]) or t["updated"]
            if age_hours(last) > STALE_HOURS:
                issues.append({"task": t["id"], "kind": "stale", "text": f"No update for {age_hours(last):.1f} h. Check the worker."})
        if t["status"] == "review":
            issues.append({"task": t["id"], "kind": "needs_review", "text": "Worker reported. Main agent must check the evidence."})
    viol = conn.execute(
        "SELECT task, text FROM events WHERE project=? AND kind='violation' ORDER BY id DESC LIMIT 20", (pid,)
    ).fetchall()
    by_id = {t["id"]: t for t in tasks}
    for v in viol:
        vt = by_id.get(v["task"])
        if vt is not None and (vt["status"] not in OPEN_TASK or vt["assignee"]):
            continue
        issues.append({"task": v["task"], "kind": "violation", "text": v["text"]})
    if tasks and all(t["status"] not in OPEN_TASK for t in tasks) and not any(t["followup"] for t in tasks):
        issues.append({"task": None, "kind": "ready_to_close", "text": "All tasks closed. Close the project."})
    return issues


FOLLOWUP_DATE = re.compile(r"^\s*(?:after\s+)?(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::\d{2})?)?\s*(?:Z|UTC)?", re.I)


def followup_not_due(text):
    """True when the follow-up starts with an ISO date or time that is still in the future."""
    m = FOLLOWUP_DATE.match(text or "")
    if not m:
        return False
    try:
        due = dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2) or '00:00'}:00+00:00")
    except ValueError:
        return False
    return due > dt.datetime.now(dt.timezone.utc)


def parse_ts(ts):
    return dt.datetime.fromisoformat(ts) if ts else None


def iso(d):
    return d.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()


def cron_field(spec, lo, hi):
    out = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            step = int(st)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
            if step > 1:
                b = hi
        out.update(range(a, b + 1, step))
    return out


def cron_next(expr, after):
    try:
        f = expr.split()
        if len(f) != 5:
            return None
        mi, ho = cron_field(f[0], 0, 59), cron_field(f[1], 0, 23)
        dom, mon = cron_field(f[2], 1, 31), cron_field(f[3], 1, 12)
        dow = {d % 7 for d in cron_field(f[4], 0, 7)}
        dom_any, dow_any = f[2] == "*", f[4] == "*"
    except ValueError:
        return None
    t = after.astimezone().replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for _ in range(8 * 24 * 60):
        wd = (t.weekday() + 1) % 7
        day_ok = (t.day in dom and wd in dow) if (dom_any or dow_any) else (t.day in dom or wd in dow)
        if t.minute in mi and t.hour in ho and t.month in mon and day_ok:
            return t
        t += dt.timedelta(minutes=1)
    return None


def claude_pid():
    pid = os.getppid()
    for _ in range(6):
        try:
            if Path(f"/proc/{pid}/comm").read_text().strip() == "claude":
                return pid
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    env = os.environ.get("CLAUDE_PID")
    return int(env) if env and env.isdigit() else None


def set_session(conn, sid, state, detail=None):
    pid = claude_pid()
    tmux = os.environ.get("TMUX", "")
    conn.execute(
        "INSERT INTO sessions (session_id,cwd,pane,tmux,pid,pid_start,state,state_ts,detail,updated) VALUES (?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(session_id) DO UPDATE SET cwd=excluded.cwd, pane=COALESCE(excluded.pane,pane), tmux=COALESCE(excluded.tmux,tmux),"
        " pid=COALESCE(excluded.pid,pid), pid_start=COALESCE(excluded.pid_start,pid_start),"
        " state=COALESCE(excluded.state,state), state_ts=CASE WHEN excluded.state IS NULL THEN state_ts ELSE excluded.state_ts END,"
        " detail=CASE WHEN excluded.state IS NULL THEN detail ELSE excluded.detail END, updated=excluded.updated",
        (sid, os.getcwd(), os.environ.get("TMUX_PANE"), tmux.split(",")[0] if tmux else None, pid,
         proc_start(pid) if pid else None, state, now(), detail, now()),
    )


def response_id(resp):
    if isinstance(resp, dict):
        for k in ("id", "job_id", "jobId", "taskId", "task_id"):
            if isinstance(resp.get(k), (str, int)):
                return str(resp[k])
        for v in resp.values():
            r = response_id(v)
            if r:
                return r
    if isinstance(resp, list):
        for v in resp:
            r = response_id(v)
            if r:
                return r
    if isinstance(resp, str):
        m = re.search(r"\b(?:id|job)\W{0,3}([A-Za-z0-9_-]{6,})", resp)
        return m.group(1) if m else None
    return None


def cmd_hook(conn, a):
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    sid = data.get("session_id")
    if not sid:
        return
    ev = data.get("hook_event_name") or a.event or ""
    marker = WAITING_DIR / sid
    if ev == "UserPromptSubmit":
        set_session(conn, sid, "busy")
        conn.execute("DELETE FROM timers WHERE session_id=? AND kind='wakeup' AND next_at<=?", (sid, iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=90))))
        marker.unlink(missing_ok=True)
    elif ev == "Stop":
        set_session(conn, sid, "idle")
        conn.execute("DELETE FROM timers WHERE session_id=? AND kind='wakeup' AND next_at<=?", (sid, now()))
        marker.unlink(missing_ok=True)
    elif ev == "StopFailure":
        set_session(conn, sid, "idle", "turn ended with an error")
        marker.unlink(missing_ok=True)
    elif ev == "SessionEnd":
        set_session(conn, sid, "ended", data.get("reason"))
        conn.execute("DELETE FROM timers WHERE session_id=?", (sid,))
        marker.unlink(missing_ok=True)
    elif ev in ("Notification", "PermissionRequest"):
        msg = str(data.get("message") or "")
        ntype = str(data.get("notification_type") or "")
        if ev == "PermissionRequest" or "permission" in ntype or "permission" in msg.lower():
            set_session(conn, sid, "waiting", msg or f"permission for {data.get('tool_name', 'a tool')}")
            WAITING_DIR.mkdir(parents=True, exist_ok=True)
            marker.touch()
    elif ev in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        tool = data.get("tool_name") or ""
        inp = data.get("tool_input") or {}
        if marker.exists():
            marker.unlink(missing_ok=True)
            set_session(conn, sid, "busy")
        if ev != "PostToolUse":
            return
        if tool == "ScheduleWakeup":
            set_session(conn, sid, None)
            conn.execute("DELETE FROM timers WHERE session_id=? AND kind='wakeup'", (sid,))
            if not inp.get("stop"):
                delay = min(3600, max(60, float(inp.get("delaySeconds") or 0)))
                conn.execute("INSERT INTO timers (session_id,key,kind,next_at,recurring,prompt,created) VALUES (?,?,?,?,0,?,?)",
                             (sid, "wakeup", "wakeup", iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delay)),
                              (inp.get("reason") or inp.get("prompt") or "")[:300], now()))
        elif tool == "CronCreate":
            set_session(conn, sid, None)
            expr = inp.get("cron") or inp.get("schedule") or inp.get("expression") or ""
            key = response_id(data.get("tool_response")) or f"cron:{expr}:{hash(inp.get('prompt', '')) & 0xffff}"
            recurring = 0 if inp.get("recurring") is False else 1
            nxt = cron_next(expr, dt.datetime.now(dt.timezone.utc))
            conn.execute("INSERT OR REPLACE INTO timers (session_id,key,kind,next_at,cron,recurring,prompt,created) VALUES (?,?,?,?,?,?,?,?)",
                         (sid, key, "cron", iso(nxt) if nxt else None, expr, recurring, str(inp.get("prompt") or "")[:300], now()))
        elif tool == "CronDelete":
            key = str(inp.get("id") or inp.get("job_id") or inp.get("jobId") or "")
            n = conn.execute("DELETE FROM timers WHERE session_id=? AND key=?", (sid, key)).rowcount
            if not n and key:
                conn.execute("DELETE FROM timers WHERE session_id=? AND kind='cron' AND key LIKE ?", (sid, f"%{key}%"))


def transcript_timers(path):
    wake, crons, last_ts = None, {}, None
    with open(path, errors="replace") as fh:
        for line in fh:
            if '"timestamp"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = d.get("timestamp") or last_ts
            last_ts = ts
            if '"tool_use"' not in line or not any(k in line for k in ("ScheduleWakeup", "CronCreate", "CronDelete")):
                continue
            for c in (d.get("message") or {}).get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                inp = c.get("input") or {}
                if c.get("name") == "ScheduleWakeup":
                    wake = None if inp.get("stop") else (ts, inp)
                elif c.get("name") == "CronCreate":
                    crons[c.get("id")] = (ts, inp)
                elif c.get("name") == "CronDelete":
                    crons = {k: v for k, v in crons.items() if str(inp.get("id")) not in json.dumps(v[1])}
    return wake, crons, last_ts


def cmd_backfill(conn, a):
    sids = {r["manager_session"] for r in conn.execute("SELECT manager_session FROM projects WHERE status NOT IN ('done','abandoned') AND manager_session IS NOT NULL")}
    sids |= {r["session_id"] for r in conn.execute("SELECT session_id FROM sessions")}
    nowd = dt.datetime.now(dt.timezone.utc)
    for sid in sorted(sids):
        files = list((Path.home() / ".claude/projects").glob(f"*/{sid}.jsonl"))
        if not files:
            print(f"{sid[:8]}: no transcript")
            continue
        wake, crons, last_ts = transcript_timers(files[0])
        have = conn.execute("SELECT state FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if not have and last_ts:
            conn.execute("INSERT INTO sessions (session_id,cwd,state,state_ts,detail,updated) VALUES (?,?,?,?,?,?)",
                         (sid, None, "idle", iso(parse_ts(last_ts.replace("Z", "+00:00"))), "backfilled from transcript", now()))
        notes = []
        if wake:
            t0 = parse_ts(wake[0].replace("Z", "+00:00"))
            fire = t0 + dt.timedelta(seconds=min(3600, max(60, float(wake[1].get("delaySeconds") or 0))))
            if fire > nowd - dt.timedelta(minutes=TIMER_GRACE_MIN) and not conn.execute("SELECT 1 FROM timers WHERE session_id=? AND kind='wakeup'", (sid,)).fetchone():
                conn.execute("INSERT INTO timers (session_id,key,kind,next_at,recurring,prompt,created) VALUES (?,?,?,?,0,?,?)",
                             (sid, "wakeup", "wakeup", iso(fire), str(wake[1].get("reason") or "")[:300], iso(t0)))
                notes.append(f"wakeup {iso(fire)[11:16]}Z")
        for key, (ts, inp) in crons.items():
            expr = inp.get("cron") or inp.get("schedule") or ""
            created = parse_ts(ts.replace("Z", "+00:00"))
            if (nowd - created).days >= 7:
                continue
            nxt = cron_next(expr, nowd)
            if not nxt:
                continue
            conn.execute("INSERT OR IGNORE INTO timers (session_id,key,kind,next_at,cron,recurring,prompt,created) VALUES (?,?,?,?,?,?,?,?)",
                         (sid, f"backfill:{key}", "cron", iso(nxt) if nxt else None, expr, 0 if inp.get("recurring") is False else 1,
                          str(inp.get("prompt") or "")[:300], iso(created)))
            notes.append(f"cron {expr}")
        conn.commit()
        print(f"{sid[:8]}: {', '.join(notes) or 'no live timer'}")


def session_activity(conn, sid) -> dict:
    out = {"label": "unknown", "since": None, "wake_at": None, "timers": [], "detail": "no hook data for this session yet"}
    if not sid:
        out["detail"] = "no session id recorded"
        return out
    r = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
    if not r:
        return out
    nowd = dt.datetime.now(dt.timezone.utc)
    grace = dt.timedelta(minutes=TIMER_GRACE_MIN)
    since = parse_ts(r["state_ts"])
    timers = []
    for t in conn.execute("SELECT * FROM timers WHERE session_id=? ORDER BY created", (sid,)):
        if t["kind"] == "cron" and t["cron"]:
            ref = max(filter(None, [parse_ts(t["created"]), since]))
            nxt = cron_next(t["cron"], ref)
        else:
            nxt = parse_ts(t["next_at"])
        timers.append({"kind": t["kind"], "key": t["key"], "cron": t["cron"], "recurring": bool(t["recurring"]),
                       "next_at": iso(nxt) if nxt else None, "prompt": t["prompt"]})
    out.update({"since": r["state_ts"], "timers": timers, "detail": r["detail"] or "", "pane": r["pane"]})
    if r["pid"]:
        st = proc_start(r["pid"])
        if st is None or (r["pid_start"] and st != r["pid_start"]):
            out.update(label="ended", detail="process is gone")
            return out
    state = r["state"]
    if state == "ended":
        out["label"] = "ended"
    elif state == "waiting":
        out["label"] = "waiting"
    elif state == "busy":
        out["label"] = "working"
    else:
        nexts = [parse_ts(t["next_at"]) for t in timers if t["next_at"]]
        due = [n for n in nexts if n < nowd - grace and (not since or n > since)]
        future = [n for n in nexts if n >= nowd - grace]
        if due:
            out.update(label="overdue", wake_at=iso(min(due)), detail=f"timer was due {iso(min(due))} and the session did not wake")
        elif future:
            out.update(label="sleeping", wake_at=iso(min(future)))
        else:
            out.update(label="idle", detail="idle with no timer")
    return out


def project_state(conn, project) -> dict:
    tasks = project_tasks(conn, project["id"])
    total = len([t for t in tasks if t["status"] != "dropped"])
    done = len([t for t in tasks if t["status"] == "done"])
    questions = [t for t in tasks if t["question"] and not t["answer"]]
    blocked = [t for t in tasks if t["status"] == "blocked"]
    active = [t for t in tasks if t["status"] in ("assigned", "doing", "review")]
    followups = [t for t in tasks if t["followup"]]
    issues = audit(conn, project)
    if project["status"] in PROJECT_CLOSED:
        state = project["status"]
    elif questions:
        state = "needs_you"
    elif blocked:
        state = "blocked"
    elif active:
        state = "in_progress"
    elif tasks and all(t["status"] not in OPEN_TASK for t in tasks):
        state = "follow_up" if followups else "ready_to_close"
    elif tasks:
        state = "not_started"
    else:
        state = "planning"
    if state == "in_progress" and any(i["kind"] == "stale" for i in issues):
        state = "stale"
    alive = manager_alive(project)
    open_nudges = conn.execute("SELECT COUNT(*) AS n FROM nudges WHERE project=? AND acked_ts IS NULL", (project["id"],)).fetchone()["n"]
    if project["status"] not in PROJECT_CLOSED and state != "needs_you":
        if alive == "dead":
            state = "orphaned"
        elif open_nudges >= NUDGE_ESCALATE_AFTER:
            state = "unresponsive"
    nxt = ""
    if state == "orphaned":
        nxt = f"Manager session ended. Resume it: cd {project['manager_cwd']} && claude --resume {project['manager_session']}, or run `ledger claim {project['id']}` in another session."
    elif state == "unresponsive":
        nxt = f"Manager ignored {open_nudges} nudges. Check {project['manager'] or project['manager_pane']}."
    elif questions:
        nxt = f"{questions[0]['id']}: {questions[0]['question']}"
    elif blocked:
        why = conn.execute("SELECT text FROM events WHERE task=? AND kind='update' AND text LIKE 'status=blocked%' ORDER BY id DESC LIMIT 1",
                           (blocked[0]["id"],)).fetchone()
        nxt = f"{blocked[0]['id']} {why['text'] if why else 'blocked'}"
    elif issues:
        nxt = issues[0]["text"] if not issues[0]["task"] else f"{issues[0]['task']}: {issues[0]['text']}"
    elif followups:
        nxt = f"{followups[0]['id']} follow-up: {followups[0]['followup']}"
    return {
        **dict(project),
        "state": state,
        "total": total,
        "done": done,
        "next": nxt,
        "issues": issues,
        "manager_alive": alive,
        "manager_activity": session_activity(conn, project["manager_session"]),
        "open_nudges": open_nudges,
        "last_event": last_event(conn, project["id"]),
        "tasks": tasks,
    }


def all_states(conn, include_closed=False):
    rows = conn.execute("SELECT * FROM projects ORDER BY updated DESC").fetchall()
    out = [project_state(conn, r) for r in rows]
    if not include_closed:
        out = [p for p in out if p["status"] not in PROJECT_CLOSED or age_hours(p["updated"]) < 72]
    return out


def cmd_new(conn, a):
    pid = a.id or slugify(a.title)
    if conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise LedgerError(f"project '{pid}' exists. Use `ledger show {pid}` or pass --id.")
    repo = a.repo or Path.cwd().name
    conn.execute(
        "INSERT INTO projects (id,title,repo,goal,status,delegate,owner,doc,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (pid, a.title, repo, a.goal, "active", 0 if a.no_delegate else 1, a.owner, a.doc, now(), now()),
    )
    if a.remote_manager:
        conn.execute("UPDATE projects SET manager=?, manager_kind='claude' WHERE id=?", (a.remote_manager, pid))
    else:
        set_manager(conn, pid, a.manager)
    log(conn, pid, None, a.actor, "created", a.goal or a.title)
    print(pid)


def cmd_merge(conn, a):
    dst = get_project(conn, a.into)
    lanes = dict(x.split("=", 1) for x in (a.lane or []))
    moved = []
    for src_id in a.sources:
        if src_id == dst["id"]:
            continue
        src = get_project(conn, src_id)
        lane = lanes.get(src_id) or src["manager"] or src_id
        mapping = {}
        for t in project_tasks(conn, src_id):
            seq = next_seq(conn, dst["id"])
            new_id = f"{dst['id']}#{seq}"
            mapping[t["id"]] = new_id
            assignee = t["assignee"] if t["assignee"] and not is_main(t["assignee"]) else lane
            title = t["title"] if t["title"].startswith(f"[{lane}]") else f"[{lane}] {t['title']}"
            conn.execute(
                "INSERT INTO tasks (id,project,seq,title,done_when,status,assignee,depends,evidence,followup,question,answer,created,updated)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_id, dst["id"], seq, title, t["done_when"], t["status"], assignee, t["depends"], t["evidence"],
                 t["followup"], t["question"], t["answer"], t["created"], t["updated"]),
            )
        for old, new in mapping.items():
            conn.execute("UPDATE tasks SET depends=REPLACE(depends, ?, ?) WHERE project=?", (old, new, dst["id"]))
            conn.execute("UPDATE events SET task=? WHERE task=?", (new, old))
        conn.execute("UPDATE events SET project=? WHERE project=?", (dst["id"], src_id))
        conn.execute("DELETE FROM nudges WHERE project=?", (src_id,))
        conn.execute("DELETE FROM tasks WHERE project=?", (src_id,))
        conn.execute("DELETE FROM projects WHERE id=?", (src_id,))
        log(conn, dst["id"], None, a.actor, "merged", f"{src_id} ({src['title']}) -> lane {lane}: {len(mapping)} tasks")
        moved.append(f"{src_id} -> {len(mapping)} tasks as {lane}")
    print("\n".join(moved) or "nothing merged")


def set_manager(conn, pid, name):
    ident = session_identity()
    cols = {**ident, "manager": name or ident["manager_session"], "manager_seen": now()}
    conn.execute(f"UPDATE projects SET {', '.join(c + '=?' for c in cols)} WHERE id=?", (*cols.values(), pid))
    return cols


def cmd_claim(conn, a):
    p = get_project(conn, a.project)
    old = p["manager"] or p["manager_session"] or "-"
    if p["manager_session"] and not is_manager_session(p) and manager_alive(p) == "alive" and not a.force:
        raise LedgerError(f"manager {old} is still alive. Ask it to hand over, or pass --force with --note.")
    cols = set_manager(conn, a.project, a.manager)
    conn.execute("UPDATE nudges SET acked_ts=?, ack_note=? WHERE project=? AND acked_ts IS NULL", (now(), "manager changed", a.project))
    log(conn, a.project, None, a.actor, "claimed", f"{old} -> {cols['manager']}" + (f" ({a.note})" if a.note else ""))
    print(f"{a.project} manager: {cols['manager']} pane {cols['manager_pane'] or '-'}")


def next_seq(conn, pid):
    row = conn.execute("SELECT COALESCE(MAX(seq),0)+1 AS n FROM tasks WHERE project=?", (pid,)).fetchone()
    return row["n"]


def cmd_add(conn, a):
    get_project(conn, a.project)
    seq = next_seq(conn, a.project)
    tid = f"{a.project}#{seq}"
    for d in (a.depends or "").split(","):
        if d:
            get_task(conn, d)
    conn.execute(
        "INSERT INTO tasks (id,project,seq,title,done_when,status,assignee,depends,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (tid, a.project, seq, a.title, a.done_when, "assigned" if a.assignee else "todo", a.assignee, a.depends, now(), now()),
    )
    log(conn, a.project, tid, a.actor, "added", a.title)
    print(tid)


def cmd_assign(conn, a):
    t = get_task(conn, a.task)
    p = get_project(conn, t["project"])
    if p["delegate"] and is_main(a.assignee):
        raise LedgerError("delegate project: assign the task to a named subagent, not to main.")
    conn.execute("UPDATE tasks SET assignee=?, status='assigned', updated=? WHERE id=?", (a.assignee, now(), a.task))
    log(conn, t["project"], a.task, a.actor, "assigned", a.assignee + (f" ({a.note})" if a.note else ""))
    print(f"{a.task} -> {a.assignee}")


def cmd_update(conn, a):
    t = get_task(conn, a.task)
    p = get_project(conn, t["project"])
    sets, vals = [], []
    status = a.status
    if status:
        if status not in TASK_STATUSES:
            raise LedgerError(f"status must be one of {', '.join(TASK_STATUSES)}")
        if status == "done":
            if not (a.evidence or t["evidence"]):
                raise LedgerError("done needs --evidence: a PR, commit, command output, trace id, or file:line.")
            if p["delegate"] and t["assignee"] and a.actor == t["assignee"]:
                raise LedgerError("a worker cannot close its own task. Set --status review. The main agent checks and closes it.")
        if status in ("doing", "review") and p["delegate"] and is_main(a.actor) and (not t["assignee"] or is_main(t["assignee"])):
            log(conn, p["id"], a.task, a.actor, "violation", f"Main agent set {status} on an undelegated task.")
        if status == "blocked" and not (a.note or a.evidence):
            raise LedgerError("blocked needs --note with the blocker and its owner.")
        sets.append("status=?")
        vals.append(status)
    for field in ("evidence", "followup", "question", "done_when"):
        v = getattr(a, field)
        if v is not None:
            sets.append(f"{field}=?")
            vals.append(v or None)
            if field == "question" and v:
                sets.append("answer=?")
                vals.append(None)
    if a.clear_followup:
        sets.append("followup=?")
        vals.append(None)
    if not sets and not a.note:
        raise LedgerError("nothing to update.")
    if sets:
        sets.append("updated=?")
        vals.append(now())
        conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", (*vals, a.task))
    parts = [x for x in [status and f"status={status}", a.note, a.evidence and f"evidence: {a.evidence}",
                         a.followup and f"follow-up: {a.followup}", a.question and f"question: {a.question}"] if x]
    log(conn, p["id"], a.task, a.actor, "update", " | ".join(parts))
    print(f"{a.task} updated")


def cmd_note(conn, a):
    pid = a.target.split("#")[0]
    get_project(conn, pid)
    tid = a.target if "#" in a.target else None
    if tid:
        get_task(conn, tid)
    log(conn, pid, tid, a.actor, "note", a.text)
    print("noted")


OWNER_EVIDENCE_SEP = " | evidence: "


def cmd_answer(conn, a):
    t = get_task(conn, a.task)
    owner = bool(getattr(a, "owner", False))
    evidence = (getattr(a, "evidence", None) or "").strip()
    if owner and not evidence:
        raise LedgerError("--owner needs --evidence: the question asked and the owner's exact choice.")
    if evidence and not owner:
        raise LedgerError("--evidence is only used with --owner.")
    conn.execute("UPDATE tasks SET answer=?, updated=? WHERE id=?", (a.text, now(), a.task))
    if owner:
        log(conn, t["project"], a.task, "owner", "answer", f"{a.text}{OWNER_EVIDENCE_SEP}{evidence}")
        print("answered as owner")
    else:
        log(conn, t["project"], a.task, a.actor, "answer", a.text)
        print("answered")


def answer_source(conn, tid) -> dict:
    row = conn.execute("SELECT actor, ts, text FROM events WHERE task=? AND kind='answer' ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    if not row:
        return {"actor": None, "ts": None, "evidence": None}
    evidence = None
    if row["actor"] == "owner" and row["text"] and OWNER_EVIDENCE_SEP in row["text"]:
        evidence = row["text"].rsplit(OWNER_EVIDENCE_SEP, 1)[1]
    return {"actor": row["actor"], "ts": row["ts"], "evidence": evidence}


def answer_label(src) -> str:
    if src["actor"] is None:
        return "(unknown)"
    if src["actor"] == "owner":
        return f"(owner, {src['ts']})"
    return f"({src['actor']})"


def cmd_close(conn, a):
    p = project_state(conn, get_project(conn, a.project))
    status = "abandoned" if a.abandon else "done"
    if status == "done" and not a.force:
        open_t = [t["id"] for t in p["tasks"] if t["status"] in OPEN_TASK]
        fu = [t["id"] for t in p["tasks"] if t["followup"]]
        if open_t or fu:
            raise LedgerError(f"cannot close: open tasks {open_t or '-'}, open follow-ups {fu or '-'}. Use --force with --note to override.")
    conn.execute("UPDATE projects SET status=?, updated=? WHERE id=?", (status, now(), a.project))
    log(conn, a.project, None, a.actor, status, a.note or "")
    print(f"{a.project} {status}")


def cmd_reopen(conn, a):
    get_project(conn, a.project)
    conn.execute("UPDATE projects SET status='active', updated=? WHERE id=?", (now(), a.project))
    log(conn, a.project, None, a.actor, "reopened", a.note or "")
    print(f"{a.project} active")


def fmt_table(headers, rows):
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    cap = lambda i: 400 if i == len(headers) - 1 else 70
    widths = [min(w, cap(i)) for i, w in enumerate(widths)]
    line = lambda r: "| " + " | ".join(str(c)[:cap(i)].ljust(widths[i]) for i, c in enumerate(r)) + " |"
    return "\n".join([line(headers), "|" + "|".join("-" * (w + 2) for w in widths) + "|", *[line(r) for r in rows]])


def cmd_status(conn, a):
    states = all_states(conn, a.all)
    if a.repo:
        states = [s for s in states if s["repo"] == a.repo]
    if a.json:
        print(json.dumps(states, indent=2, default=str))
        return
    if not states:
        print("No projects.")
        return
    order = {"needs_you": 0, "orphaned": 0, "unresponsive": 0, "blocked": 1, "stale": 2, "follow_up": 3, "ready_to_close": 4, "in_progress": 5,
             "not_started": 6, "planning": 7, "done": 8, "abandoned": 9}
    states.sort(key=lambda s: (order.get(s["state"], 9), s["repo"] or ""))
    rows = []
    for s in states:
        name = f"**{s['id']}**" if s["state"] in ("needs_you", "blocked", "orphaned", "unresponsive") else s["id"]
        rows.append([name, s["repo"] or "", s["state"], f"{s['done']}/{s['total']}", s["next"] or "-"])
    print(fmt_table(["Project", "Repo", "State", "Done", "Next move"], rows))


def cmd_show(conn, a):
    s = project_state(conn, get_project(conn, a.project))
    if a.json:
        print(json.dumps(s, indent=2, default=str))
        return
    print(f"# {s['title']}  [{s['id']}]  {s['state']}  {s['done']}/{s['total']} done")
    print(f"repo: {s['repo']}  delegate: {'yes' if s['delegate'] else 'no'}  doc: {s['doc'] or '-'}")
    if s["goal"]:
        print(f"goal: {s['goal']}")
    rows = []
    for t in s["tasks"]:
        extra = t["question"] and not t["answer"] and f"Q: {t['question']}" or t["followup"] and f"FU: {t['followup']}" or t["evidence"] or t["done_when"] or ""
        rows.append([t["id"], t["status"], t["assignee"] or "-", t["title"], extra])
    if rows:
        print(fmt_table(["Task", "Status", "Owner", "Title", "Evidence / next"], rows))
    for t in s["tasks"]:
        if t["answer"]:
            print(f"ANSWER {t['id']}: {t['answer']}")
    if s["issues"]:
        print("\nChecks:")
        for i in s["issues"]:
            print(f"- [{i['kind']}] {i['task'] or ''} {i['text']}")
    if a.log:
        print("\nLog:")
        for e in conn.execute("SELECT * FROM events WHERE project=? ORDER BY id DESC LIMIT ?", (a.project, a.log)):
            print(f"{e['ts']} {e['actor']:<14} {e['kind']:<9} {e['task'] or '':<22} {e['text'] or ''}")


def cmd_check(conn, a):
    projects = [get_project(conn, a.project)] if a.project else conn.execute(
        "SELECT * FROM projects WHERE status NOT IN ('done','abandoned')").fetchall()
    found = 0
    for p in projects:
        for i in audit(conn, p):
            found += 1
            print(f"{p['id']}\t{i['kind']}\t{i['task'] or '-'}\t{i['text']}")
    if not found:
        print("OK: no delegation or completion issues.")
    sys.exit(1 if found and a.strict else 0)


def cmd_list(conn, a):
    for r in conn.execute("SELECT id, repo, status, title FROM projects ORDER BY updated DESC"):
        print(f"{r['id']}\t{r['repo']}\t{r['status']}\t{r['title']}")


def cmd_export(conn, a):
    s = project_state(conn, get_project(conn, a.project))
    out = [f"# {s['title']} ledger", "", f"Project id: `{s['id']}`. Source of truth: `ledger show {s['id']}`. This file is an export.", "",
           f"- **State:** {s['state']} ({s['done']}/{s['total']} done)", f"- **Repo:** {s['repo']}", f"- **Goal:** {s['goal'] or '-'}", "",
           "| Task | Status | Owner | Title | Done when | Evidence | Follow-up |", "|---|---|---|---|---|---|---|"]
    esc = lambda x: (x or "").replace("|", "\\|").replace("\n", " ")
    for t in s["tasks"]:
        out.append(f"| {t['id']} | {t['status']} | {esc(t['assignee'])} | {esc(t['title'])} | {esc(t['done_when'])} | {esc(t['evidence'])} | {esc(t['followup'])} |")
    text = "\n".join(out) + "\n"
    if a.out:
        Path(a.out).write_text(text)
        print(a.out)
    else:
        print(text)


def cmd_events(conn, a):
    q = "SELECT * FROM events" + (" WHERE project=?" if a.project else "") + " ORDER BY id DESC LIMIT ?"
    rows = conn.execute(q, ((a.project, a.n) if a.project else (a.n,))).fetchall()
    for e in reversed(rows):
        print(f"{e['ts']} {e['project']:<24} {e['task'] or '':<26} {e['actor']:<14} {e['kind']:<9} {e['text'] or ''}")


ACTION_ORDER = ["answer_unread", "needs_review", "stale", "violation", "main_owns_task", "not_delegated",
                "no_tasks", "followup_open", "ready_to_close"]
RENUDGE_HOURS = float(os.environ.get("LEDGER_RENUDGE_HOURS", "6"))


def manager_actions(state) -> list:
    acts = [i for i in state["issues"] if i["kind"] in ACTION_ORDER]
    return sorted(acts, key=lambda i: ACTION_ORDER.index(i["kind"]))


def fingerprint(acts) -> str:
    return ",".join(sorted(f"{i['kind']}:{i['task'] or '-'}" for i in acts))


def nudge_text(state, acts) -> str:
    lines = [f"Ledger nudge for project {state['id']} ({state['title']}). You are its manager. Open items:"]
    for n, i in enumerate(acts, 1):
        lines.append(f"{n}. [{i['kind']}] {i['task'] or ''} {i['text']}".replace("  ", " "))
    lines.append(f"Run `ledger next {state['id']}` and act on each item. Then run `ledger ack {state['id']} --note \"<what you did>\"`.")
    lines.append("Before you end the turn, arm a timer (ScheduleWakeup 1200 s) while any item is open, so the watcher sees you as sleeping, not idle.")
    return "\n".join(lines)


def print_actions(state, acts):
    print(f"## {state['id']} ({state['state']}, {state['done']}/{state['total']} done) {state['title']}")
    for n, i in enumerate(acts, 1):
        print(f"{n}. [{i['kind']}] {i['task'] or '-'}: {i['text']}")
    if not acts:
        print("No action. Wait for workers.")


def managed_by_me(conn):
    return [r for r in conn.execute("SELECT * FROM projects WHERE status NOT IN ('done','abandoned') ORDER BY updated DESC")
            if is_manager_session(r)]


def cmd_next(conn, a):
    projects = [get_project(conn, a.project)] if a.project else managed_by_me(conn)
    if not projects:
        print("This session manages no open project. Run `ledger mine --all` or `ledger claim <project>`.")
        return
    for p in projects:
        s = project_state(conn, p)
        acts = manager_actions(s)
        for i in acts:
            if i["kind"] == "answer_unread":
                i["text"] = f"Answer {answer_label(answer_source(conn, i['task']))}: {get_task(conn, i['task'])['answer']}. Act on it, then clear the question."
        print_actions(s, acts)
        for nd in conn.execute("SELECT * FROM nudges WHERE project=? AND acked_ts IS NULL ORDER BY id", (p["id"],)):
            print(f"   unacked nudge #{nd['id']} from {nd['by']} at {nd['ts']}")
        print()


def cmd_mine(conn, a):
    rows = conn.execute("SELECT * FROM projects ORDER BY updated DESC").fetchall()
    if not a.all:
        rows = [r for r in rows if is_manager_session(r)]
    out = []
    for r in rows:
        s = project_state(conn, r)
        out.append([s["id"], s["repo"] or "", s["state"], f"{s['done']}/{s['total']}", s["manager"] or "-",
                    s["manager_pane"] or "-", s["manager_alive"], activity_text(s["manager_activity"]), len(manager_actions(s))])
    print(fmt_table(["Project", "Repo", "State", "Done", "Manager", "Pane", "Alive", "Activity", "Actions"], out) if out else "No projects.")


def activity_text(act) -> str:
    if act["label"] == "sleeping":
        mins = (parse_ts(act["wake_at"]) - dt.datetime.now(dt.timezone.utc)).total_seconds() / 60
        return f"sleeping, wakes in {mins:.0f}m" if mins >= 0 else "sleeping, wake due now"
    if act["label"] == "overdue":
        return f"overdue since {act['wake_at'][11:16]}Z"
    return act["label"]


def api_sessions(conn):
    managers = {}
    for p in conn.execute("SELECT id, manager_session FROM projects WHERE status NOT IN ('done','abandoned')"):
        if p["manager_session"]:
            managers.setdefault(p["manager_session"], []).append(p["id"])
    out = []
    for r in conn.execute("SELECT * FROM sessions ORDER BY updated DESC"):
        act = session_activity(conn, r["session_id"])
        if act["label"] != "ended" or age_hours(r["updated"]) < 24:
            out.append({"session_id": r["session_id"], "pane": r["pane"], "cwd": r["cwd"], "updated": r["updated"],
                        "activity": act, "projects": managers.get(r["session_id"], [])})
    return out


def cmd_sessions(conn, a):
    managers = {}
    for p in conn.execute("SELECT id, manager, manager_session FROM projects WHERE status NOT IN ('done','abandoned')"):
        if p["manager_session"]:
            managers.setdefault(p["manager_session"], []).append(p["id"])
    rows = conn.execute("SELECT * FROM sessions ORDER BY updated DESC").fetchall()
    out = []
    for r in rows:
        act = session_activity(conn, r["session_id"])
        if act["label"] == "ended" and not a.all:
            continue
        timers = "; ".join(f"{t['kind']} {t['cron'] or ''} next {(t['next_at'] or '?')[11:16]}Z".replace("  ", " ") for t in act["timers"]) or "-"
        out.append([r["session_id"][:8], r["pane"] or "-", activity_text(act), timers, ",".join(managers.get(r["session_id"], [])) or "-",
                    (r["cwd"] or "").replace(str(Path.home()), "~")])
    if a.json:
        print(json.dumps([{"session_id": r["session_id"], "pane": r["pane"], "cwd": r["cwd"], "activity": session_activity(conn, r["session_id"]),
                           "projects": managers.get(r["session_id"], [])} for r in rows], indent=2))
        return
    print(fmt_table(["Session", "Pane", "Activity", "Timers", "Manages", "Cwd"], out) if out else "No session data yet.")


def cmd_task(conn, a):
    t = get_task(conn, a.task)
    p = get_project(conn, t["project"])
    print(f"Task {t['id']}: {t['title']}")
    print(f"Project: {p['title']} ({p['id']}), repo {p['repo']}. Goal: {p['goal'] or '-'}")
    print(f"Status: {t['status']}. Owner: {t['assignee'] or '-'}. Manager: {p['manager'] or '-'}")
    print(f"Done when: {t['done_when'] or '(not set: ask the manager)'}")
    for d in (t["depends"] or "").split(","):
        if d:
            dt_ = get_task(conn, d)
            print(f"Depends on {d} [{dt_['status']}]: {dt_['title']}. Evidence: {dt_['evidence'] or '-'}")
    if t["evidence"]:
        print(f"Evidence so far: {t['evidence']}")
    if t["question"]:
        src = answer_source(conn, a.task)
        label = f" {answer_label(src)}" if t["answer"] else ""
        print(f"Question: {t['question']}  Answer: {t['answer'] or '(none yet)'}{label}")
        if t["answer"] and src["evidence"]:
            print(f"Owner evidence: {src['evidence']}")
    for e in conn.execute("SELECT * FROM events WHERE task=? ORDER BY id DESC LIMIT 8", (a.task,)).fetchall()[::-1]:
        print(f"  {e['ts']} {e['actor']}: {e['text']}")
    print(f"Report: ledger --as <your-name> update {t['id']} --status doing|review|blocked --note ... --evidence ...")


def cmd_inbox(conn, a):
    states = [project_state(conn, r) for r in conn.execute("SELECT * FROM projects WHERE status NOT IN ('done','abandoned')")]
    rows = []
    for s in states:
        for t in s["tasks"]:
            if t["question"] and not t["answer"]:
                rows.append(["question", s["id"], t["id"], t["question"]])
            if t["status"] == "blocked":
                rows.append(["blocked", s["id"], t["id"], s["next"] if s["state"] == "blocked" else t["title"]])
        if s["state"] in ("orphaned", "unresponsive"):
            rows.append([s["state"], s["id"], "-", s["next"]])
        if any(i["kind"] == "ready_to_close" for i in s["issues"]):
            rows.append(["ready_to_close", s["id"], "-", "All tasks closed. The manager has not closed it."])
    order = ["question", "orphaned", "unresponsive", "blocked", "ready_to_close"]
    rows.sort(key=lambda r: order.index(r[0]))
    print(fmt_table(["Why", "Project", "Task", "Detail"], rows) if rows else "Nothing needs you.")


def sweep_rows(conn):
    rows = []
    for p in conn.execute("SELECT * FROM projects WHERE status NOT IN ('done','abandoned') ORDER BY updated DESC").fetchall():
        s = project_state(conn, p)
        acts = manager_actions(s)
        fp = fingerprint(acts)
        last = conn.execute("SELECT * FROM nudges WHERE project=? ORDER BY id DESC LIMIT 1", (p["id"],)).fetchone()
        if last and not set(filter(None, fp.split(","))) <= set(filter(None, (last["fingerprint"] or "").split(","))):
            last = None
        open_n = s["open_nudges"]
        act = s["manager_activity"]
        if not acts:
            action, why = "none", "no open manager action"
        elif not p["manager_session"] and not p["manager_pane"]:
            action, why = "escalate", "project has no recorded manager"
        elif s["manager_alive"] == "dead" or act["label"] == "ended":
            action, why = "escalate", "manager session ended"
        elif act["label"] == "waiting":
            action, why = "escalate", f"manager waits on a permission prompt: {act['detail']}"
        elif act["label"] == "working":
            action, why = "wait", f"manager is working (turn started {act['since']})"
        elif act["label"] == "sleeping" and parse_ts(act["wake_at"]) <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=NUDGE_COOLDOWN_MIN):
            action, why = "wait", f"timer armed, wakes at {act['wake_at']}"
        elif open_n >= NUDGE_ESCALATE_AFTER:
            action, why = "escalate", f"{open_n} nudges without ack"
        elif last and not last["acked_ts"] and age_hours(last["ts"]) * 60 < NUDGE_COOLDOWN_MIN:
            action, why = "wait", f"same items nudged {age_hours(last['ts']) * 60:.0f} min ago"
        elif last and last["acked_ts"] and age_hours(last["ts"]) < RENUDGE_HOURS:
            action, why = "wait", f"manager acked these items {age_hours(last['acked_ts']):.1f} h ago"
        else:
            action, why = "nudge", ("new items" if not last else "items still open") + f"; manager {act['label']}"
        rows.append({
            "project": p["id"], "title": p["title"], "repo": p["repo"], "state": s["state"], "action": action, "why": why,
            "manager": {"name": p["manager"], "kind": p["manager_kind"], "session": p["manager_session"], "pane": p["manager_pane"],
                        "tmux_socket": p["manager_tmux"], "cwd": p["manager_cwd"], "alive": s["manager_alive"], "seen": p["manager_seen"],
                        "activity": act},
            "open_nudges": open_n, "fingerprint": fp, "items": acts,
            "message": nudge_text(s, acts) if acts else "",
            "resume": f"cd {p['manager_cwd']} && claude --resume {p['manager_session']}" if p["manager_kind"] == "claude" else None,
        })
    return rows


def cmd_sweep(conn, a):
    rows = sweep_rows(conn)
    if not a.all:
        rows = [r for r in rows if r["action"] != "none"]
    if a.json:
        print(json.dumps(rows, indent=2))
        return
    if not rows:
        print("Nothing to nudge.")
        return
    print(fmt_table(["Project", "Action", "Why", "Manager", "Pane", "Activity", "Items"],
                    [[r["project"], r["action"], r["why"], r["manager"]["name"] or "-", r["manager"]["pane"] or "-",
                      activity_text(r["manager"]["activity"]), len(r["items"])] for r in rows]))


def cmd_nudge(conn, a):
    p = get_project(conn, a.project)
    s = project_state(conn, p)
    acts = manager_actions(s)
    text = a.text or nudge_text(s, acts)
    conn.execute("INSERT INTO nudges (ts, project, to_addr, fingerprint, text, by) VALUES (?,?,?,?,?,?)",
                 (now(), a.project, a.to or p["manager"], fingerprint(acts), text, a.actor))
    log(conn, a.project, None, a.actor, "nudge", f"to {a.to or p['manager']}: {len(acts)} items")
    print(f"nudge recorded for {a.project}")


def cmd_ack(conn, a):
    get_project(conn, a.project)
    n = conn.execute("UPDATE nudges SET acked_ts=?, ack_note=? WHERE project=? AND acked_ts IS NULL",
                     (now(), a.note, a.project)).rowcount
    log(conn, a.project, None, a.actor, "ack", a.note or "")
    print(f"acked {n} nudges")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        conn = connect()
        try:
            if self.path.startswith("/api/events"):
                from urllib.parse import parse_qs, urlparse
                q = parse_qs(urlparse(self.path).query)
                pid = (q.get("project") or [""])[0]
                rows = conn.execute("SELECT * FROM events WHERE project=? ORDER BY id DESC LIMIT 300", (pid,)).fetchall()
                self.send(200, json.dumps([dict(r) for r in rows]))
            elif self.path.startswith("/api/state"):
                closed = "closed=1" in self.path
                events = [dict(e) for e in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 80")]
                self.send(200, json.dumps({"projects": all_states(conn, closed), "events": events, "now": now(),
                                           "stale_hours": STALE_HOURS, "sessions": api_sessions(conn)}, default=str))
            else:
                self.send_static()
        finally:
            conn.close()

    def send_static(self):
        import mimetypes
        from urllib.parse import unquote, urlparse
        path = unquote(urlparse(self.path).path)
        if not WEB_DIR.is_dir():
            if path in ("/", "/index.html"):
                self.send(200, HTML_PATH.read_bytes(), "text/html; charset=utf-8")
            else:
                self.send(404, '{"error":"not found"}')
            return
        root = WEB_DIR.resolve()
        rel = path.lstrip("/") or "index.html"
        for cand in (rel, f"{rel}.html", f"{rel}/index.html"):
            f = (root / cand).resolve()
            if f.is_file() and root in f.parents:
                ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                    ctype += "; charset=utf-8"
                self.send(200, f.read_bytes(), ctype)
                return
        nf = root / "404.html"
        self.send(404, nf.read_bytes() if nf.is_file() else b"not found", "text/html; charset=utf-8")

    def do_POST(self):
        if self.path != "/api/action":
            self.send(404, '{"error":"not found"}')
            return
        if self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
            self.send(403, '{"error":"origin"}')
            return
        conn = connect()
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            ns = argparse.Namespace(actor=OWNER, **body.get("args", {}))
            action = {"answer": cmd_answer, "close": cmd_close, "reopen": cmd_reopen, "note": cmd_note}.get(body.get("action"))
            if not action:
                raise LedgerError("unknown action")
            with conn:
                action(conn, ns)
            self.send(200, '{"ok":true}')
        except (LedgerError, TypeError, ValueError) as e:
            self.send(400, json.dumps({"error": str(e)}))
        finally:
            conn.close()


def cmd_serve(conn, a):
    conn.close()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"Ledger dashboard: http://127.0.0.1:{a.port}  (Ctrl-C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def build_parser():
    ap = argparse.ArgumentParser(prog="ledger", description="Shared task ledger for delegated agent work.")
    ap.add_argument("--as", dest="actor", default=os.environ.get("LEDGER_ACTOR", "main"),
                    help="Who writes this entry: main, or the subagent name. Env: LEDGER_ACTOR.")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("new", help="Create a project.")
    p.add_argument("title")
    p.add_argument("--id")
    p.add_argument("--repo", help="Default: current directory name.")
    p.add_argument("--goal")
    p.add_argument("--doc", help="Path of a plan or markdown ledger file.")
    p.add_argument("--owner", default=OWNER)
    p.add_argument("--no-delegate", action="store_true", help="Allow the main agent to do tasks itself.")
    p.add_argument("--manager", help="Your session address from ListAgents, for example 'haloai-1-49 [1b30a8]'.")
    p.add_argument("--remote-manager", help="Name another session as manager without capturing this session. It runs `ledger claim` later.")
    p.set_defaults(fn=cmd_new)

    p = sp.add_parser("hook", help="Claude Code hook entry. Reads the hook JSON on stdin and records session state and timers.")
    p.add_argument("event", nargs="?")
    p.set_defaults(fn=cmd_hook)

    p = sp.add_parser("backfill-timers", help="Read session transcripts and record timers armed before the hooks were installed.")
    p.set_defaults(fn=cmd_backfill)

    p = sp.add_parser("sessions", help="Show each Claude session: working, sleeping (timer armed), idle, overdue, waiting, or ended.")
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_sessions)

    p = sp.add_parser("merge", help="Move all tasks and history of projects into one project.")
    p.add_argument("sources", nargs="+")
    p.add_argument("--into", required=True)
    p.add_argument("--lane", action="append", help="source=assignee for tasks without a worker, for example dr3-monitor=DR3.")
    p.set_defaults(fn=cmd_merge)

    p = sp.add_parser("claim", help="Make this session the manager of a project.")
    p.add_argument("project")
    p.add_argument("--manager", help="Your session address from ListAgents.")
    p.add_argument("--force", action="store_true")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_claim)

    p = sp.add_parser("next", help="Manager: ordered actions for your projects.")
    p.add_argument("project", nargs="?")
    p.set_defaults(fn=cmd_next)

    p = sp.add_parser("mine", help="Projects that this session manages.")
    p.add_argument("--all", action="store_true", help="Every project, with its manager.")
    p.set_defaults(fn=cmd_mine)

    p = sp.add_parser("task", help="Worker: full context of one task.")
    p.add_argument("task")
    p.set_defaults(fn=cmd_task)

    p = sp.add_parser("inbox", help="Owner: everything that waits for you.")
    p.set_defaults(fn=cmd_inbox)

    p = sp.add_parser("sweep", help="Watcher: which managers to nudge or escalate.")
    p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=cmd_sweep)

    p = sp.add_parser("nudge", help="Watcher: record a nudge you sent.")
    p.add_argument("project")
    p.add_argument("--to")
    p.add_argument("--text")
    p.set_defaults(fn=cmd_nudge)

    p = sp.add_parser("ack", help="Manager: confirm you acted on the nudges.")
    p.add_argument("project")
    p.add_argument("--note", required=True)
    p.set_defaults(fn=cmd_ack)

    p = sp.add_parser("add", help="Add a task to a project.")
    p.add_argument("project")
    p.add_argument("title")
    p.add_argument("--done-when", help="Acceptance check that proves the task is done.")
    p.add_argument("--assignee")
    p.add_argument("--depends", help="Comma-separated task ids.")
    p.set_defaults(fn=cmd_add)

    p = sp.add_parser("assign", help="Give a task to a subagent.")
    p.add_argument("task")
    p.add_argument("assignee")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_assign)

    p = sp.add_parser("update", help="Change task status, evidence, follow-up, or question.")
    p.add_argument("task")
    p.add_argument("--status", choices=TASK_STATUSES)
    p.add_argument("--evidence")
    p.add_argument("--followup", help="Open follow-up item. Pass '' to clear.")
    p.add_argument("--clear-followup", action="store_true")
    p.add_argument("--question", help="A decision only the owner can make. Pass '' to clear.")
    p.add_argument("--done-when")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_update)

    p = sp.add_parser("note", help="Add a log line to a project or task.")
    p.add_argument("target", help="project or project#n")
    p.add_argument("text")
    p.set_defaults(fn=cmd_note)

    p = sp.add_parser("answer", help="Answer an open question on a task.")
    p.add_argument("task")
    p.add_argument("text")
    p.add_argument("--owner", action="store_true", help="Record the owner's own answer (actor 'owner'). Needs --evidence.")
    p.add_argument("--evidence", help="With --owner: the question asked and the owner's exact choice.")
    p.set_defaults(fn=cmd_answer)

    p = sp.add_parser("close", help="Close a project as done or abandoned.")
    p.add_argument("project")
    p.add_argument("--abandon", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_close)

    p = sp.add_parser("reopen", help="Reopen a closed project.")
    p.add_argument("project")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_reopen)

    p = sp.add_parser("status", help="One row per project, for a status report.")
    p.add_argument("--all", action="store_true", help="Include old closed projects.")
    p.add_argument("--repo")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sp.add_parser("show", help="Tasks, checks, and log of one project.")
    p.add_argument("project")
    p.add_argument("--log", type=int, default=0, help="Show the last N log lines.")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_show)

    p = sp.add_parser("check", help="Find undelegated, stale, unreviewed, or unclosed work.")
    p.add_argument("project", nargs="?")
    p.add_argument("--strict", action="store_true", help="Exit 1 when an issue exists.")
    p.set_defaults(fn=cmd_check)

    p = sp.add_parser("list", help="List project ids.")
    p.set_defaults(fn=cmd_list)

    p = sp.add_parser("export", help="Write the project as a markdown ledger.")
    p.add_argument("project")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_export)

    p = sp.add_parser("log", help="Recent log lines.")
    p.add_argument("project", nargs="?")
    p.add_argument("-n", type=int, default=40)
    p.set_defaults(fn=cmd_events)

    p = sp.add_parser("serve", help="Run the local dashboard.")
    p.add_argument("--port", type=int, default=int(os.environ.get("LEDGER_PORT", "7788")))
    p.set_defaults(fn=cmd_serve)
    return ap


def main():
    a = build_parser().parse_args()
    if a.cmd == "hook":
        try:
            conn = connect()
            with conn:
                cmd_hook(conn, a)
        except Exception as e:
            log_path = DB_PATH.parent / "hook-errors.log"
            with open(log_path, "a") as fh:
                fh.write(f"{now()} {type(e).__name__}: {e}\n")
        return
    if a.cmd == "serve":
        cmd_serve(connect(), a)
        return
    conn = connect()
    try:
        with conn:
            a.fn(conn, a)
    except LedgerError as e:
        print(f"ledger: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
