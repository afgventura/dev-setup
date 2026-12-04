---
name: ledger
description: "Run a request as a delegated project on a shared task ledger, or watch all ledger projects and nudge their manager sessions. Use for /ledger, 'write a ledger', 'delegate to ur subagents', 'u're forbidden to write code', 'show me the ledger', 'status update', or '/ledger watch'."
user-invocable: true
disable-model-invocation: false
---

# Ledger

This skill is the standing version of this owner prompt:

> Write a ledger as a shared task list. Delegate every task to your subagents. You are forbidden to write code directly. Keep your context minimal. Run independent work in parallel. Drive it with a timer and do not wait for me. Test every change. Do not hand over until every ledger item is checked.

The ledger is one SQLite store that every repo and every session shares. The `ledger` CLI (`~/.local/bin/ledger`, source `scripts/ledger.py`) reads and writes it. The owner uses the dashboard (`ledger serve`, http://127.0.0.1:7788), `ledger inbox`, or `ledger status`.

## Roles and their queries

| Role | Question | Command |
|---|---|---|
| Owner | What waits for me? | `ledger inbox` (questions, orphaned or unresponsive managers, blocked tasks, projects ready to close) |
| Owner | What is in progress, has follow-ups, or is done? | `ledger status`, or the dashboard |
| Owner | Who manages project X, and is it alive? | `ledger mine --all` |
| Manager | Which projects are mine? | `ledger mine` (matched by this session id) |
| Manager | What do I do now? | `ledger next [project]`: answers to act on, reviews, stale workers, undelegated tasks, follow-ups, close |
| Manager | I acted on a nudge | `ledger ack <project> --note "<what you did>"`. Any `main` write from the manager session also acks |
| Manager | Take over a project | `ledger claim <project> --manager "<your ListAgents name [ref]>"` |
| Worker | What is my task? | `ledger task <project>#<n>` (done-when, dependency evidence, answers, history) |
| Worker | Report | `ledger --as <name> update <project>#<n> --status doing\|review\|blocked ...` |
| Watcher | Which manager needs a nudge? | `ledger sweep [--json]` (action: nudge, wait, escalate) |
| Owner or watcher | Which session has a timer, and which is really idle? | `ledger sessions` (working, sleeping with a timer, idle with no timer, overdue, waiting on a permission prompt, ended) |
| Watcher | I sent a nudge | `ledger nudge <project> --to "<name [ref]>"` |

## Choose the mode from the arguments

| Arguments | Mode |
|---|---|
| A task, a file path, an issue, or a pasted request | **Start**: run the manager procedure |
| `status`, empty, or "show me the ledger" | **Status**: run `ledger inbox`, then `ledger status`. Report one row per project |
| `resume <project-id>` | **Resume**: run `ledger claim <id>` if `ledger mine` does not list it, then `ledger next <id>`, then continue at manager step 5 |
| `watch` | **Watch**: run the watcher procedure |
| `self <task>` | **Start** with `--no-delegate`. Use it only when the owner says that you may write code |

## Hard rules

1. In a delegate project, the main agent does not edit source files, configs, or migrations. The main agent plans, briefs, reviews, and records. Subagents do the work. The CLI logs a `violation` when the main agent sets `doing` on an undelegated task, and the dashboard shows it in red.
2. Every task has a `--done-when` check before you assign it.
3. A worker sets `review` with evidence. Only the main agent sets `done`, after it reads the diff or the primary evidence.
4. Every decision that only the owner can make goes into `--question` on its task. Continue with all other tasks.
5. Never close a project with an open task or an open follow-up.
6. Use the subagent model that the repo rules set. In HaloAI this is Haiku (`model: "haiku"`), and fork subagents are not allowed.
7. Subagents never run `tsc`, `pnpm typecheck`, a full test suite, or other commands that saturate the machine.
8. For a fleet or multi-host change, the first task proves the change on one unit. Rollout tasks depend on it.
9. A loop that runs over many Claude sessions (for example the client onboarding loop) is one project. Its coordinator session is the manager. Each sub session is a worker lane: it writes with `--as <lane>`, puts `[<lane>]` at the start of each task title, and never runs `ledger new`. The onboarding loop project is `onboarding-loop`, and the Onboarding monitor manages it.

## Manager procedure

1. **Gate.** Load the repo routing skills first (in HaloAI: `/repo-safety`, then the domain skills). Check that the work is not already done on `origin/main` or in an open PR. Restate the literal ask in one line.
2. **Register.** Call `ListAgents`. Its first line names this session, for example `haloai-1-49 [1b30a8]`. Then run this command from the repo root:
   `ledger new "<title>" --id <short-slug> --goal "<literal ask>" --manager "<name [ref]>" [--doc <path>]`
   The CLI also records the session id, tmux pane, process, and cwd, so that the watcher can find this session and check that it is alive. When the owner gives an existing ledger file, make one task for each open item in it.
3. **Write the task list.** Make one task for each unit of work that one subagent can finish and prove alone:
   `ledger add <id> "<task>" --done-when "<observable check>" [--depends <id>#<n>]`
   Order the tasks as investigate, build, test, ship, then validate. Show the list to the owner in one table, then continue.
4. **Delegate.** For each ready task, run `ledger assign <id>#<n> <agent-name>` and start one subagent, in parallel. Build the brief from [references/subagent-brief.md](references/subagent-brief.md).
5. **Drive.** On every pass (a subagent finishes, a nudge arrives, or a wakeup fires):
   1. Run `ledger next <id>` and act on each item in order. `answer_unread`: act on the owner answer, then clear the question with `ledger update <task> --question ''`. `needs_review`: check the evidence, then set `done`, or send it back with `--status doing --note "<gap>"`. `stale`: look at the worker, then restart or rebrief it. `not_delegated`: assign it. `followup_open`: make it a task, finish it, or clear it with a reason. `ready_to_close`: go to step 7.
   2. If a watcher nudged you, run `ledger ack <id> --note "<what you did>"`.
   3. Keep a fallback wakeup (`ScheduleWakeup` 1200 to 1800 s) while any task is open.
6. **Ship.** Follow the repo shipping path (in HaloAI: `/finalize-change`, `/deploy-runbook`, `/validate-production-change`). Record each PR and deploy as evidence.
7. **Close.** Run `ledger close <id> --note "<one-line result>"`. If the owner keeps a markdown ledger in the repo, run `ledger export <id> --out <path>` first.

## Watcher procedure

The owner starts one Claude session with `/ledger watch` and leaves it running. The watcher never does project work. It only finds managers, nudges them, and escalates to the owner.

1. Run `ledger sweep --json`. For each row:
   - `nudge`: find the manager with `ListAgents`. Match the row `manager.name` (`name [ref]`) first. If the name is not found, match `manager.pane` with the tmux column. Send `message` with `SendMessage` to that exact `name [ref]`, then run `ledger nudge <project> --to "<name [ref]>"`. If the manager is not a Claude session (`manager.kind` is not `claude`), send the message with `tmux -S <manager.tmux_socket> send-keys -t <manager.pane> "<message>" Enter`.
   - `wait`: do nothing.
   - `escalate`: do not nudge. Tell the owner the project, the reason, and the `resume` command if the session ended. Do not resume or claim a project yourself unless the owner asks.
2. Report to the owner only when something changed: new nudges sent, new escalations, or projects that closed. Then run `ledger inbox` and include its rows.
3. Schedule the next pass with `ScheduleWakeup` 1200 s. Use `noop: true` when nothing was sent or escalated.

### Session activity and timers

User-level Claude Code hooks (`~/.claude/settings.json`) run `ledger hook` on UserPromptSubmit, Stop, StopFailure, SessionEnd, Notification, PermissionRequest, and PostToolUse for ScheduleWakeup, CronCreate, and CronDelete. The ledger stores the state of each session and its armed timers. `ledger backfill-timers` reads transcripts to record timers that sessions armed before the hooks existed.

| Activity | Meaning | Sweep action |
|---|---|---|
| working | A turn is running. | wait |
| sleeping | Idle, with a wakeup or cron timer that fires later. | wait if it fires within the nudge cooldown |
| idle | Idle, with no timer. The session does not come back alone. | nudge if it has open actions |
| overdue | A timer was due more than `LEDGER_TIMER_GRACE_MIN` (default 10) minutes ago, and no turn ran after it. | nudge |
| waiting | A permission prompt blocks the session. A nudge cannot help. | escalate to the owner |
| ended | The process is gone. | escalate |

Tune the watcher with `LEDGER_NUDGE_COOLDOWN_MIN` (default 60), `LEDGER_RENUDGE_HOURS` (default 6, for the same items after an ack), `LEDGER_NUDGE_ESCALATE_AFTER` (default 3 unacked nudges), and `LEDGER_STALE_HOURS` (default 2).

## Report format

For a status request, print `ledger inbox` and `ledger status`. Bold the rows that wait for an owner decision. Do not paste worker transcripts. In the final report, give the done count, the evidence for each shipped task, the open follow-ups, and each open question.

## CLI reference

```
ledger new <title> --id <slug> --goal <text> --manager "<name [ref]>" [--repo r] [--doc path] [--no-delegate]
ledger claim <project> --manager "<name [ref]>" [--force --note why]
ledger add <project> <title> --done-when <check> [--assignee a] [--depends p#1,p#2]
ledger assign <project>#<n> <agent>
ledger [--as <agent>] update <project>#<n> [--status todo|assigned|doing|review|blocked|done|dropped]
       [--evidence text] [--followup text] [--clear-followup] [--question text] [--note text]
ledger note <project>[#<n>] <text>          ledger answer <project>#<n> <text>
ledger next [<project>]   ledger mine [--all]   ledger task <project>#<n>   ledger inbox
ledger sweep [--json] [--all]   ledger nudge <project> [--to addr]   ledger ack <project> --note text
ledger status [--repo r] [--json]           ledger show <project> [--log N]
ledger check [<project>] [--strict]         ledger log [<project>] [-n N]
ledger close <project> [--abandon] [--force --note why]   ledger reopen <project>
ledger export <project> [--out file]        ledger serve [--port 7788]
ledger sessions [--all] [--json]            ledger backfill-timers      ledger hook (Claude Code hook entry)
ledger new ... --remote-manager "<name [ref]>"   (name another session as manager, it then runs claim)
ledger merge <src>... --into <project> [--lane src=LANE ...]   (moves tasks and history, prefixes titles with [LANE])
```

## Dashboard source

The dashboard is a Next.js static export built on the Circle template (MIT, shadcn/ui). The source is in `~/Workspace/agent-ledger-ui`: the ledger code is in `components/ledger/` and `lib/ledger/`. After a UI change, run `~/Workspace/agent-ledger-ui/build-ledger.sh`. It builds the app and copies it to `~/.agents/skills/ledger/web`, which `ledger serve` serves. If that folder is missing, `ledger serve` falls back to `scripts/dashboard.html`.
